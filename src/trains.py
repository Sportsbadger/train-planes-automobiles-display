import requests
import re
import xmltodict
from xml.sax.saxutils import escape


class TrainDataError(ValueError):
    """National Rail did not return a usable departure board."""


def _local_names(value):
    if isinstance(value, dict):
        result = {key.rsplit(':', 1)[-1]: _local_names(item)
                  for key, item in value.items() if not key.startswith('@')}
        return result["#text"] if set(result) == {"#text"} else result
    if isinstance(value, list):
        return [_local_names(item) for item in value]
    return value


def _items(value):
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return [value] if isinstance(value, dict) else []


def _mapping(value):
    return value if isinstance(value, dict) else {}


def removeBrackets(originalName):
    return re.split(r" \(", originalName)[0] if isinstance(originalName, str) else ""


def isTime(value):
    return isinstance(value, str) and re.fullmatch(r"\d{2}:\d{2}", value) is not None


def joinwithCommas(listIN):
    return ", ".join(listIN)[::-1].replace(",", "dna ", 1)[::-1]


def removeEmptyStrings(items):
    return filter(None, items)


def joinWith(items, joiner: str):
    filtered_list = removeEmptyStrings(items)
    return joiner.join(filtered_list)


def joinWithSpaces(*args):
    return joinWith(args, " ")


def prepareServiceMessage(operator):
    if not operator:
        return ""
    return joinWithSpaces("A" if operator not in ['Elizabeth Line', 'Avanti West Coast'] else "An", operator, "Service")


def prepareLocationName(location, show_departure_time):
    location_name = removeBrackets(location['lt7:locationName'])

    if not show_departure_time:
        return location_name
    else:
        scheduled_time = location["lt7:st"]
        try:
            expected_time = location["lt7:et"]
        except KeyError:
            # as per api docs, it's 'at' if there isn't an 'et':
            expected_time = location["lt7:at"]
        departure_time = expected_time if isTime(expected_time) else scheduled_time
        formatted_departure = joinWith(["(", departure_time, ")"], "")
        return joinWithSpaces(location_name, formatted_departure)


def prepareCarriagesMessage(carriages):
    if not carriages or str(carriages) == "0":
        return ""
    else:
        return joinWithSpaces("formed of", str(carriages), "coaches.")


def ArrivalOrder(ServicesIN):
    ServicesOUT = []
    for servicenum, eachService in enumerate(ServicesIN):
        STDHour = int(eachService['lt4:std'][0:2])
        STDMinute = int(eachService['lt4:std'][3:5])
        if (STDHour < 2):
            STDHour += 24  # this prevents a 12am departure displaying before a 11pm departure
        STDinMinutes = STDHour * 60 + STDMinute  # this service is at this many minutes past midnight
        ServicesOUT.append(eachService)
        ServicesOUT[servicenum]['sortOrder'] = STDinMinutes
    ServicesOUT = sorted(ServicesOUT, key=lambda k: k['sortOrder'])
    return ServicesOUT


def ProcessDepartures(journeyConfig, APIOut):
    """Parse SOAP boards without depending on namespace prefixes or optional nodes."""
    try:
        envelope = _mapping(_local_names(xmltodict.parse(APIOut)).get("Envelope"))
        body = _mapping(envelope.get("Body"))
    except Exception as err:
        raise TrainDataError("Invalid National Rail XML") from err
    if "Fault" in body:
        raise TrainDataError("National Rail returned a SOAP fault")
    response = _mapping(body.get("GetDepBoardWithDetailsResponse"))
    board = _mapping(response.get("GetStationBoardResult"))
    station = board.get("locationName")
    if not isinstance(station, str) or not station:
        raise TrainDataError("National Rail response contains no station board")

    trains = _items(_mapping(board.get("trainServices")).get("service"))
    buses = _items(_mapping(board.get("busServices")).get("service"))
    services = trains + buses
    if trains and buses:
        def time_order(service):
            scheduled = service.get("std")
            if not isTime(scheduled):
                return 24 * 60 + 120
            hour, minute = map(int, scheduled[:5].split(":"))
            return (hour + (24 if hour < 2 else 0)) * 60 + minute
        services.sort(key=time_order)

    show_times = journeyConfig.get("individualStationDepartureTime", False)
    departures = []
    for service in services:
        destinations = [
            removeBrackets(location.get("locationName"))
            for location in _items(_mapping(service.get("destination")).get("location"))
        ]
        destination = " & ".join(filter(None, destinations)) or "Unknown destination"
        scheduled = service.get("std") or ""
        expected = ("Cancelled" if str(service.get("isCancelled", "")).lower() == "true"
                    else service.get("etd") or scheduled)
        operator = service.get("operator") or ""
        carriages = service.get("length") or 0
        departure = {
            "aimed_departure_time": scheduled,
            "expected_departure_time": expected,
            "destination_name": destination,
            "operator": operator,
            "carriages": carriages,
        }
        if isinstance(service.get("platform"), str) and service["platform"]:
            departure["platform"] = service["platform"]
        elif service in buses:
            departure["platform"] = "bus"
        portions = []
        for section in _items(_mapping(service.get("subsequentCallingPoints")).get("callingPointList")):
            names = []
            for point in _items(section.get("callingPoint")):
                name = removeBrackets(point.get("locationName"))
                if not name:
                    continue
                if show_times:
                    time = point.get("et") or point.get("at")
                    time = time if isTime(time) else point.get("st")
                    if isTime(time):
                        name += f" ({time})"
                names.append(name)
            if names:
                portions.append(names)
        if len(portions) > 1:
            calling = " with a portion going to ".join(joinwithCommas(names) for names in portions)
        elif portions and len(portions[0]) > 1:
            calling = joinwithCommas(portions[0]) + "."
        else:
            calling = (portions[0][0] if portions else destination) + " only."
        departure["calling_at_list"] = joinWithSpaces(
            calling, "--" if portions else "",
            prepareServiceMessage(operator), prepareCarriagesMessage(carriages),
        )
        departures.append(departure)
    return departures, station


def loadDeparturesForStation(journeyConfig, apiKey, rows):
    if journeyConfig["departureStation"] == "":
        raise ValueError(
            "Please configure the departureStation environment variable")

    if apiKey is None:
        raise ValueError(
            "Please configure the apiKey environment variable")

    APIRequest = """
        <x:Envelope xmlns:x="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ldb="http://thalesgroup.com/RTTI/2017-10-01/ldb/" xmlns:typ4="http://thalesgroup.com/RTTI/2013-11-28/Token/types">
        <x:Header>
            <typ4:AccessToken><typ4:TokenValue>""" + escape(apiKey) + """</typ4:TokenValue></typ4:AccessToken>
        </x:Header>
        <x:Body>
            <ldb:GetDepBoardWithDetailsRequest>
                <ldb:numRows>""" + escape(str(rows)) + """</ldb:numRows>
                <ldb:crs>""" + escape(journeyConfig["departureStation"]) + """</ldb:crs>
                <ldb:timeOffset>""" + escape(str(journeyConfig["timeOffset"])) + """</ldb:timeOffset>
                <ldb:filterCrs>""" + escape(journeyConfig["destinationStation"]) + """</ldb:filterCrs>
                <ldb:filterType>to</ldb:filterType>
                <ldb:timeWindow>120</ldb:timeWindow>
            </ldb:GetDepBoardWithDetailsRequest>
        </x:Body>
    </x:Envelope>"""

    headers = {'Content-Type': 'text/xml'}
    apiURL = "https://lite.realtime.nationalrail.co.uk/OpenLDBWS/ldb11.asmx"

    # Bound both connection and response waits so a stalled railway API cannot
    # leave the background refresh running indefinitely.
    response = requests.post(apiURL, data=APIRequest, headers=headers, timeout=(5, 15))
    response.raise_for_status()
    APIOut = response.text

    Departures, departureStationName = ProcessDepartures(journeyConfig, APIOut)

    return Departures, departureStationName
