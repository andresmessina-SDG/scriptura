"""Draw the map behind Scripture in Stone, by day and by night.

    python3 tools/stone/build_map.py DIR

DIR holds four files of Natural Earth's 1:10m data (public domain), from
github.com/nvkelso/natural-earth-vector, folder geojson: ne_10m_land,
ne_10m_minor_islands, ne_10m_lakes, ne_10m_rivers_lake_centerlines.

It writes data/archaeology/map/{day,night}.png, longitude 11–50°E and
latitude 16–43°N, evenly scaled, as archaeology_charts expects: it shows down
to 24°N, and more of the south where its window has the room. The
lakes and rivers are the ancient ones: no reservoirs.
"""
import json
import os
import sys

import cairo

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..',
                   'data', 'archaeology', 'map')
LON0, LON1, LAT0, LAT1 = 11.0, 50.0, 16.0, 43.0
W = 2340                                   # 60 px to a degree
H = round(W * (LAT1 - LAT0) / (LON1 - LON0))

LAKES = {'Dead Sea', 'Sea of Galilee', 'Lake Van', 'Lake Urmia', 'Lake Tuz',
         'Lake Sevan', 'Beyşehir', 'Eğirdir'}
RIVERS = {'Nile', 'Euphrates', 'Tigris', 'Jordan', 'Al Furat', 'Firat', 'Dicle',
          'Karun', 'Orontes', 'Rosetta Branch', 'Damietta Branch', 'Shatt al Arab',
          "Shatt al 'Arab", 'Al Furat (Euphrates)', 'Murat'}

#: sea, land, the wash along the shore (nearest last), shoreline, water inland
DAY = ((0.835, 0.878, 0.890), (0.949, 0.925, 0.878), (0.790, 0.845, 0.860),
       (0.560, 0.630, 0.650), (0.640, 0.735, 0.760))
NIGHT = ((0.106, 0.129, 0.145), (0.196, 0.184, 0.169), (0.130, 0.160, 0.180),
         (0.370, 0.420, 0.440), (0.270, 0.340, 0.370))


def lines(geometry):
    kind, c = geometry['type'], geometry['coordinates']
    if kind == 'LineString':
        yield c
    elif kind in ('Polygon', 'MultiLineString'):
        yield from c
    elif kind == 'MultiPolygon':
        for polygon in c:
            yield from polygon


def load(folder, name, keep=None):
    with open(os.path.join(folder, name + '.geojson'), encoding='utf-8') as f:
        features = json.load(f)['features']
    for feature in features:
        if feature['geometry'] is None:
            continue
        if keep is not None and feature['properties'].get('name') not in keep:
            continue
        for line in lines(feature['geometry']):
            if any(LON0 - 2 < p[0] < LON1 + 2 and LAT0 - 2 < p[1] < LAT1 + 2
                   for p in line):
                yield line


def trace(cr, shapes, close):
    cr.new_path()
    for shape in shapes:
        for i, point in enumerate(shape):
            x = (point[0] - LON0) / (LON1 - LON0) * W
            y = (LAT1 - point[1]) / (LAT1 - LAT0) * H
            (cr.line_to if i else cr.move_to)(x, y)
        if close:
            cr.close_path()


def draw(folder, name, inks):
    sea, land, wash, shore, water = inks
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    cr = cairo.Context(surface)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    cr.set_source_rgb(*sea)
    cr.paint()
    ground = [*load(folder, 'ne_10m_land'), *load(folder, 'ne_10m_minor_islands')]
    trace(cr, ground, True)
    for width in (44, 26, 12):              # deeper toward the shore
        cr.set_source_rgba(*wash, 0.45)
        cr.set_line_width(width)
        cr.stroke_preserve()
    cr.set_source_rgb(*land)
    cr.fill_preserve()
    cr.set_source_rgb(*shore)
    cr.set_line_width(2.2)
    cr.stroke()
    trace(cr, load(folder, 'ne_10m_rivers_lake_centerlines', RIVERS), False)
    cr.set_source_rgb(*water)
    cr.set_line_width(3.0)
    cr.stroke()
    trace(cr, load(folder, 'ne_10m_lakes', LAKES), True)
    cr.set_source_rgb(*sea)
    cr.fill_preserve()
    cr.set_source_rgb(*shore)
    cr.set_line_width(1.8)
    cr.stroke()
    surface.write_to_png(os.path.join(OUT, name + '.png'))


if __name__ == '__main__':
    draw(sys.argv[1], 'day', DAY)
    draw(sys.argv[1], 'night', NIGHT)
