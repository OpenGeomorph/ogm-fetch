# Selecting

{func}`~ogm_fetch.select` chooses among the candidates of a search. It looks at their metadata
only, so it needs no download:

```python
from ogm_fetch import search, select

candidates = search(grid, "2024-06-01/2024-08-31", "sentinel-2-l2a", max_cloud_cover=20)
acquisitions = select(candidates, grid)

best = acquisitions[0]
print(best.day, best.coverage, best.cloud_cover, [c.id for c in best.candidates])
```

## Acquisitions

A grid often lies on more than one item: two Sentinel-2 tiles, two Landsat scenes of one path,
or two parts of one tile that the catalogue keeps as separate items. `select` therefore does not
choose items but acquisitions. An {class}`~ogm_fetch.Acquisition` holds the candidates of one
source and platform taken on the same day in UTC, which is one overpass of the satellite.

For each acquisition, `select` measures `coverage`, the share of the grid that its items cover
together, from their footprints in the catalogue. Items that overlap are not counted twice.
`cloud_cover` is the cloud cover of its items as the catalogue states it, averaged with the part
of the grid each item covers as weight. It is the cloud cover of whole items, not of the grid,
and it is `None` if one of the items states none.

Acquisitions that do not reach the grid at all are left out.

## Ranking

The acquisitions are ranked, best first:

1. by the order of their source in `prefer`, if given,
2. by the share of the grid they cover, in whole percent,
3. by their cloud cover, those without one last,
4. by how far they began from `near`, if given,
5. by the ID of their first item.

Coverage is compared in whole percent, so that an acquisition covering 99.8 % of the grid is not
put behind one covering all of it but with more cloud.

The first acquisition is the choice. The others are fallbacks, for when the first cannot be read
or turns out to be unusable. The next step is {doc}`download`.

## Options

`prefer` names the sources to choose from, most preferred first, when the candidates of several
searches are combined; candidates of other sources are left out. A name that ogm-fetch does not
know is an error at once, rather than an empty result:

```python
candidates = search(grid, period, "sentinel-2-l2a") + search(grid, period, "landsat-c2-l2")
acquisitions = select(candidates, grid, prefer=["sentinel-2-l2a", "landsat-c2-l2"])
```

`near` is a time with a time zone to stay close to, for example the date of a field survey.

`exclude` takes IDs of items to leave out, for example items that could not be read. `select`
keeps no state between calls; to skip an item again, exclude it again.
