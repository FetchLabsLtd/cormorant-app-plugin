# Cormorant for Home Assistant

Plays your own recording on a speaker when a camera sees something where it
shouldn't be, such as a dog by the sofa. It works with
[Frigate](https://frigate.video) and needs Cormorant Pro on your iPhone or iPad.

## What you need

- Home Assistant 2026.10 or later
- The [Frigate integration](https://github.com/blakeblackshear/frigate-hass-integration),
  which provides a sensor for each thing in each camera and zone
- A speaker Home Assistant can play a file on
- Cormorant Pro

## Setting it up

1. [Open this repository in the Marketplace](https://my.home-assistant.io/redirect/hacs_repository/?owner=FetchLabsLtd&repository=cormorant-home-assistant&category=integration)
   and install it. The Marketplace is part of Home Assistant from 2026.11. It
   asks you to connect a GitHub account the first time you add something that
   isn't in its catalogue. Once that's done, open the link again. On 2026.10
   the same link opens [HACS](https://hacs.xyz), if you have it, and you need to
   restart Home Assistant afterwards.

   To install it by hand, copy `custom_components/cormorant` into the
   `custom_components` folder beside your `configuration.yaml`, and restart.
2. [Add Cormorant](https://my.home-assistant.io/redirect/config_flow_start/?domain=cormorant),
   which is also under Settings, Devices and Services, Add Integration.
3. Add your recording under Media, My media.
4. On Cormorant's page, choose Add sound rule. The first time, it shows a code
   to scan with your phone, which connects the app.

To watch one spot and not the whole picture, draw a zone in Frigate first.

## What you get

Each rule has a switch, a Play Now button to try it, and when it last played.
You choose the sensors, how long something has to stay, the recording, speakers
and volume, and when to stay quiet.

There's also a blueprint, "Play a sound when a camera sees something", and an
action, `cormorant.play`, for your own automations. The blueprint is updated
with the integration unless you've changed or deleted your copy.

## What it can't do

- It can't tell what a dog is doing, only that it has stayed there.
- Expect a few seconds between something arriving and the sound.
- Speakers that don't report their volume are left at the rule's volume.
- Playing a file on a HomePod through Home Assistant doesn't work for everyone.
  Try the Play Now button before relying on it.

## Pro and privacy

The app sends your purchase, as signed by the App Store, to your own Home
Assistant over your own network. It's checked there against Apple's certificate.
Only a fingerprint of the purchase, when it was signed and when it ends are
kept. Nothing is sent to Fetch Labs.

A subscription's renewal is passed on when you open the app at home. Rules carry
on for 16 days after the last known end, so there's no rush.

## Working on it

```
uv venv --python 3.14 && uv pip install -r requirements-test.txt
.venv/bin/python -m pytest
```
