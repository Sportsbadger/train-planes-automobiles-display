![](assets/full-logo.png)

**A replica, near real-time, miniature UK railway station train departure sign based upon a Raspberry Pi Zero and 256x64 SPI OLED display(s). Uses the publicly available [OpenLDBWS API by National Rail Enquiries](https://www.nationalrail.co.uk/).**

## Highlights

- **See local departures**: Display the departures from your local station at home for up-to-date train information.
- **3D-printable cases**: Print your own miniature case to keep everything tidy - both desktop and 'hanging' style available.
- **Dual display support**: Run two displays each showing departures from different platforms from a single Raspberry Pi.
- **Scrolls next X trains**: Loops through a user-defined number of next trains
- **Optional aircraft modes**: Alternates with readsb/tar1090 ADS-B aircraft, persistent ADS-B record boards, and docker-planefence Plane-Alert boards when configured

![](assets/blog-header.jpg)
![](docs/images/completed-unit.jpg)

## How to build

**Check out [the documentation](/docs/01-getting-started.md) for full hardware/software requirements and complete build guide.**

- [Getting Started](/docs/01-getting-started.md)
- [Connecting the display to the Pi](/docs/02-connecting-the-display-to-the-pi.md)
- [Assembling the Case](/docs/03-assembling-the-case.md)
- [Configuration](/docs/04-configuration.md)

## Quick start (balenaCloud)

The recommended deployment path uses balenaCloud for fleet management and OTA updates.

[![balena deploy button](https://balena.io/deploy.svg)](https://dashboard.balena-cloud.com/deploy?repoUrl=https://github.com/Sportsbadger/train-planes-automobiles-display&defaultDeviceType=raspberry-pi)

1. Create a balenaCloud account.
2. Deploy using the button above.
3. Set the required `trainApiKey` in the balenaCloud dashboard and optionally adjust other [configuration variables](/docs/04-configuration.md).

## Configuration overview

The only required environment variable for train mode is the OpenLDBWS `trainApiKey`. Optional ADS-B and Plane-Alert boards can be added to the rotation. All settings and layout templates are documented in [Configuration](/docs/04-configuration.md).

Set `systemScrollSpeed` (pixels per second, default `50`) to adjust animation speed independently of the Raspberry Pi model and `systemTargetFPS`.

For future development, see [Project handover](PROJECT_HANDOVER.md) and the [Code review and improvement backlog](CODE_REVIEW.md).

## Local development (headless)

You can run the display loop on a development machine without a connected OLED by using `systemHeadless=True`.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-common.txt
export trainApiKey="your-openldbws-api-key"
export trainDepartureStation="PAD"
export systemHeadless="True"
python src/main.py
```

If you are running on a Raspberry Pi with the OLED attached, omit `systemHeadless` to render to the display.

For Raspberry Pi installations use `requirements.txt` (includes native GPIO and SPI drivers).
See [Release 0.7.0](RELEASE_NOTES.md) for the reliability upgrade, statistics migration, backup procedure and verification checklist.

## Credits

This is a fork of [this repo](https://github.com/chrisys/train-departure-display)

"These are the credits from the originator of this work - [Chris Crocker-White ](https://github.com/chrisys) - full credit goes to them. 

A big thanks to [Chris Hutchinson](https://github.com/chrishutchinson/) who originally started this project and inspired me to develop it further. [Blake](https://github.com/ghostseven) made some further improvements and this project was forked from [there](https://github.com/ghostseven/UK-Train-Departure-Display).

The fonts used were painstakingly put together by `DanielHartUK` and can be found on GitHub at https://github.com/DanielHartUK/Dot-Matrix-Typeface - A huge thanks for making that resource available!

Thanks to [@jajasilver](https://github.com/jajsilver/UK-Train-Departure-Display-NRE) and [@MatthewAscough](https://github.com/MatthewAscough/UK-Train-Departure-Display-NRE) for forming the basis of the OpenLDBWS implementation.

Thanks to [@cr3ative](https://github.com/cr3ative) and [@CalamityJames](https://github.com/CalamityJames) for the huge performance improvements and clean up in v0.5.0."

