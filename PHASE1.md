# Phase 1 integration report

## Verified

Docker Desktop on Linux arm64 ran the non-root diagnostic image on the default bridge. Django checks and eight simulated TV tests passed. The Commons probe retrieved metadata for [Earthrise](https://commons.wikimedia.org/wiki/File:Earthrise.jpg), checked the public-domain label, copyright flag and empty restrictions, then downloaded and decoded a 3000 × 2400 JPEG in memory. No TV was contacted. These checks demonstrate retrieval for one file only.

Use Wikimedia Commons as the first candidate for automated rotation. Review [reuse guidance](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia) for each selected work, preserve creator and source information, and follow [API etiquette](https://www.mediawiki.org/wiki/API:Etiquette). Before automated use add a maintained contact URL to the diagnostic user agent, caching and backoff. The probe only accepts the tested metadata combination. CC0 and topic search remain future work.

Keep Unsplash out of automated rotation unless the provider confirms this use. Its [API guidelines](https://help.unsplash.com/en/articles/2511245-unsplash-api-guidelines) require hotlinking, attribution and download reporting and restrict wallpaper applications. The old Django download action remains unchanged. Do not expose it as a production service.

## Reproduce

Run from the repository root. This diagnostic image has its own dependency pins pending the production dependency refresh. It exposes no HTTP service.

```sh
docker build -f Dockerfile.probe -t framesurfer:probe .
docker run --rm --network bridge framesurfer:probe test surfer.test_probe
docker run --rm --network bridge framesurfer:probe probe_commons
```

## Hardware results

The bridged container uploaded a 3840 × 2160 JPEG with matte none as MY_F0012. On the original connection the SDK raised KeyError for missing value and content_id after upload. Fresh connections confirmed selection of MY_F0012, then restoration of MY_F0009 twice. The probe now separates upload, selection and readback sessions. The test photo remains in the library. The owner visually confirmed the display changes. Token reuse remains unverified.

After initial timeouts, two fresh bridged containers reached a QN65LS03AAFXZA over TCP 8002. Both reported power on and Art Mode inactive and stopped before upload. Firmware was unknown. A third container confirmed active Art Mode and read current artwork MY_F0009. The TV reported 11 matte types including none, modernthin and shadowbox. The SDK reported no cached or stored token despite successful access. Token reuse, upload and selection remain unverified.

Use a trusted LAN. samsungtvws 2.6.0 uses outbound TCP 8002 and an additional TV-advertised TCP endpoint for the upload. Its certificate verification is disabled. Restrict egress to the intended TV during this test. No inbound port publishing is configured. The 120-second container deadline guards against blocking SDK calls.

Set TV to the reserved private IPv4 address and JPEG to an absolute path to an owner-approved JPEG. Put the TV in Art Mode, run inspection and approve FrameSurfer on the TV. Repeat in a fresh container. Check for a cached token and no new pairing prompt. Protect the volume as a credential. Use separate volumes if an address is reassigned.

```sh
docker run --rm --network bridge -v framesurfer-probe:/data framesurfer:probe probe_tv "$TV"
```

Only after inspection succeeds, run the following to add a permanent item to the TV library and select it. Optionally append --matte with a supported ID. The probe does not restore the previous artwork or delete uploads.

```sh
docker run --rm --network bridge -v framesurfer-probe:/data \
  --mount "type=bind,src=$JPEG,dst=/sample.jpg,readonly" \
  framesurfer:probe probe_tv "$TV" --display /sample.jpg
```

Record model, firmware from TV settings if missing, matte support, actual ports, pairing reuse, uploaded ID, matching readback and visual confirmation. Repeat inspection during normal viewing and while offline. Expect a safe stop without switching modes. A mode change during selection is still possible. After a timeout or uncertain upload inspect the TV library before retrying. Do not share tokens or raw SDK logs.
