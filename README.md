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
3. Choose which iPhone or iPad to connect. For the one you're using, tap Open
   Cormorant. For another one, scan the code with its camera. To connect more
   later, tap the gear beside Cormorant on its page.
4. In the app, go to App Settings, Home Assistant, and choose New Sound Rule. Draw
   round the spot, record your message, and pick a speaker.

## Updating

Home Assistant lists an update under Settings when there is one. After installing
it, Home Assistant asks you to restart, as it can't swap an integration that's
running. Your rules, messages and connected phones are kept.

Coming from 0.1, connect each phone again afterwards, with the gear on
Cormorant's page. Your rules carry on until then.

## Removing it

1. In the app, go to App Settings, Home Assistant, and choose Disconnect.
2. In Home Assistant, go to Settings, Devices and Services, Cormorant. Open the
   menu with three dots and choose Delete. This also deletes your rules, the
   messages you recorded in the app, the history, and what it knew of your
   purchase and phones. Sounds of your own under My media are kept, and so is
   the blueprint if you've changed it or an automation uses it.
3. Remove Cormorant in the Marketplace, or in HACS. Do step 2 first, or Home
   Assistant can't tidy up. It asks for a restart to finish.

## What you get

In the app:

- Draw the spot on the camera's picture, and record the message in your own voice.
- Get a notification once it's known whether it moved, with the footage, and
  buttons to play it again or stop for the night.
- Put a message on your camera alerts, to play on a speaker from your phone or
  Apple Watch while you're at home.
- Keep the speakers quiet while your alerts are paused, or in a Quiet Place.
- See how often it has happened this week and last, and who it was, if Frigate
  knows your dogs' names.

In Home Assistant, each rule has a switch, a Play Now button, and when it last
played. You can make rules there too, from any sensor. Those can be played and
stopped in the app, but are changed where they were made.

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
kept.

Your messages, rules and history stay in Home Assistant. So do the pauses and
quiet times of each phone that asks for them to be followed. Quiet Places are
sent without their location, only whether they're keeping alerts back.

If you ask to be told how it went, Home Assistant sends the notification through
Cormorant's alert service, which Fetch Labs runs, as Frigate does for alerts. It
says which rule played, on which camera, when, and whether it moved. The service
decrypts it just long enough to pass it on, and doesn't store or log it. Nothing
else is sent to Fetch Labs.

The app signs what it asks for with a key from the code, so nobody else on your
network can. The key itself is never sent.

A subscription's renewal is passed on when you open the app at home. Rules carry
on for 16 days after the last known end, so there's no rush.

## Working on it

```
uv venv --python 3.14 && uv pip install -r requirements-test.txt
.venv/bin/python -m pytest
```
