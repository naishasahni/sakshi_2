import json, pyproj
from shapely.geometry import shape
from shapely.ops import transform

to_m = pyproj.Transformer.from_crs(4326, 32643, always_xy=True).transform
for f in json.load(open("data/parcels.geojson"))["features"]:
    s = transform(to_m, shape(f["geometry"])).buffer(-10)
    print(f["properties"]["id"], "expect about", round(s.area / 100))