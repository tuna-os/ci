# Flatpak builder image pull time (tuna-os/installer)

Spike for tuna-os/ci#177, measured 2026-12-26. It follows
tuna-os/installer#577, whose numbers are in that repo's
`docs/ci-setup-tax.md` (run 51931702778): in the 7 days from
2026-12-19T09:19:26Z, `Initialize containers` took 1227.0 job-minutes in
`flatpak.yml` and 770.3 in `flatpak-frontends.yml`.

**Result: do not build our own image now.** A slimmer one would save an
estimated 20–35 s per job. We would have to publish and rebuild three images
on two architectures.

## Current images: pull time (measured)

`Initialize containers` step of successful jobs on hosted runners, from the
public Actions jobs API. This is a sample of successful installer runs of
`flatpak.yml`, `flatpak-frontends.yml` and `e2e.yml` created in the 7 days
above. Sizes are compressed layer totals from the registry manifests, for the
digests installer pins.

| image | size, MB (amd64 / arm64) | arch | jobs | median s | p90 s | range s |
|---|---|---|---|---|---|---|
| `gnome-51` | 2101 / 2002 | amd64 | 35 | 100 | 110 | 65–122 |
| `gnome-51` | | arm64 | 15 | 96 | 101 | 81–104 |
| `kde-6.11` | 2415 / 2329 | amd64 | 15 | 127 | 140 | 82–146 |
| `freedesktop-25.08` | 1829 / 1748 | amd64 | 14 | 80 | 92 | 57–104 |
| `fedora:45` (e2e, for comparison) | 75 / - | amd64 | 8 | 5 | 6 | 4–42 |

The step includes the download, the extraction and filling the
`/var/lib/flatpak` volume from the image. The job records do not split them.

## What is in the image (measured)

All three images share about 646 MB of base layers and a 137 MB
flatpak-builder layer (amd64). The rest is one `flatpak install` layer. The
table splits that layer by ref. Each file was compressed on its own, so the
figures are close to, but not exactly, their share of the layer.

| ref (compressed MB, amd64) | gnome-51 | kde-6.11 | freedesktop-25.08 |
|---|---|---|---|
| Sdk | 433 | 741 | 349 |
| Platform | 417 | 396 | 244 |
| Platform.Locale and Sdk.Locale | 251 | 268 | 246 |
| GL.default | 178 | 175 | 175 |
| codecs-extra | 16 | 15 | 15 |
| other | 3 | 15 | 3 |
| layer total | 1317 | 1631 | 1044 |

The manifests need the Sdk and Platform, so those stay. Locale, GL and
codecs-extra are the candidates to drop: 445 MB (21%) of `gnome-51`, 458 MB
(19%) of `kde-6.11`, 436 MB (24%) of `freedesktop-25.08`.

## Slimmer image (estimated, not measured)

No slim image was built or pulled: that needs a container engine and a
published image. The range comes from the current images:

- low: the time falls in proportion to size (19–24%), about 19–24 s a job;
- high: each MB removed saves what separates the three images from each other,
  about 0.08 s (median 80 s at 1829 MB, 127 s at 2415 MB), about 35 s a job.

At the job-minutes above and a mean pull of about 100 s, that is roughly
400–700 job-minutes a week out of 1997. Each build job gets about half a
minute shorter.

This assumes the build does not download the dropped refs again. That is not
verified. If it does, the saving shrinks or disappears.

## Cache options on hosted runners (not measured)

- A job-level `container:` is pulled before the first step, so `actions/cache`
  cannot feed it. Using a cached `docker save` archive means replacing
  `container:` and the `flatpak-builder` action with our own `docker run`
  steps. It still downloads and loads gigabytes, in a repository cache limited
  to 10 GB (see [cache-strategy.md](cache-strategy.md)).
- Hosted jobs run on separate machines, so one pull cannot be shared.

## Why not adopt

- Cost: upstream publishes no image without these refs. Ours would have to be
  rebuilt whenever a runtime updates, for GNOME, KDE and Freedesktop on amd64
  and arm64. A stale runtime is updated during the build, which downloads it
  again and has failed with `Invalid cross-device link` (see the comments in
  installer's `flatpak.yml`).
- Gain: about half a minute per job, estimated. The repository is public, so
  standard hosted runner minutes are not billed.

Look again if upstream offers a slimmer tag, or if these pulls start to limit
job slots. The first step then is one hosted-runner pull of a trial image, to
replace the estimate with a measurement. No build or gate changes.
