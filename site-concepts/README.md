# Two alternative websites

Two complete directions for the Scriptura site, to compare with the live one.
Neither is served: the live site is still built from `site/` into `docs/`.

- `a-glossed-page/`: the site as a glossed Bible page. John 1 in the centre,
  the Greek, the church and the cross-references in the margins. It wears the
  app's seven papers, and the margin alphabets, both from `site/site.js`
  (`papers.js`). Its ornament is drawn by `ornament.py` from the shapes in the
  illuminated S, as masks that take the gold of the paper.
  `living.js` grows that ornament stroke by stroke from `ornament.js`, lights it
  as gold leaf with WebGL, and answers a chosen word. Without scripts the masks
  stand in; with reduced motion everything is simply there.
- `b-purple-codex/`: gilt capitals on purple, after the sixth-century purple
  Gospel books. One verse taken deeper, then the app.

To look at them:

    python3 -m http.server -d site-concepts

`shared/` holds what both use. `build.py` writes `shared/data.js` and the
Garamond and Noto fonts from the app's own files, and draws the hymn with the
app's own engraver (`engraving.py`). Three things are not written by it:

- Commissioner is cut from the npm package `@fontsource-variable/commissioner`
  (the `full` files, with `slnt` and `VOLM` pinned to 0). SIL OFL 1.1.
- The app pictures come from `data/screenshots/` and `docs/assets/img/en/`, the scroll from
  `data/archaeology/images/`.
- `matthew.jpg` is the Commons scan named in `tools/oldmaster_plates.toml`,
  public domain, trimmed at the edges.

`build.py` also puts right three slips in the live site's data, which `site/`
still has: `archēa` for `archē`, the entry for G3778 (οὗτος, which has its
neighbour οὔτε's text), and the `<the>` and `<obj.>` glosses.

It also differs from the live site in the margins: Calvin (Pringle's
translation, from ccel.org) speaks on every verse, Theodore of Mopsuestia is
left out, quotation marks are curled and long Greek vowels marked.

The text is English only. The Spanish and Russian links go to the live pages
until a direction is chosen.
