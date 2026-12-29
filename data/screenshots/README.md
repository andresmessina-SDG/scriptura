# Screenshots

These PNGs are the app's store screenshots. The AppStream metainfo
(`data/io.github.andresmessina_SDG.Scriptura.metainfo.xml.in`) lists
them, GNOME Software shows them on the app's page, and the repo README
embeds them. The one of Scripture in Art is the default.

## How they are made

They are rendered from the real app, not captured by hand:

```
python3 tools/render-site-shots.py --store
```

renders the twelve below in English, at twice the pixels, each window with
its corners and shadow on a clear ground, in Slate, the dark paper; Today
alone is in light. `STORE` in the tool says which. `--shots 08-today,10-hymnal`
renders only those. Only open Bible texts appear: the tool runs the app
with a scratch home that holds nothing else.

The website's pictures use the same scenes, in three languages:

```
python3 tools/render-site-shots.py --sword DIR
python3 tools/build-site.py --crops
```

`DIR` is a SWORD library that holds the Russian Open Bible. The second
command cuts the phone pictures and rebuilds the pages.

The photograph in `09-scripture-in-stone.png` is by Osama S. M. Amin,
CC BY-SA 4.0, from Wikimedia Commons.

## How the metainfo points at these files

Each `<image>` URL tracks the `main` branch:

```
https://raw.githubusercontent.com/andresmessina-SDG/scriptura/main/data/screenshots/<file>.png
```

So a refreshed screenshot is the file overwritten in place and pushed to
`main`. Push before building the Flatpak: `appstreamcli compose` drops a
URL that does not answer yet, without an error.

## The files

Versions already out point at every one, so keep their names and their
subjects. Renaming one means editing the metainfo to match.

| File | Caption (as in the metainfo) |
| --- | --- |
| `01-read-the-difference.png` | One verse in every English Bible you have, with the Hebrew above, beside the Bible you are reading |
| `02-bible-family-tree.png` | The Bible Family Tree: the English Bibles read today and the Bibles they came from |
| `03-interlinear-greek.png` | The Greek New Testament word by word, with meaning, grammar and Strong's number under each word |
| `04-voices-of-the-church.png` | Voices of the Church: what the fathers and medieval teachers wrote on the verse you are reading |
| `05-scripture-in-art.png` | Art for the passage: Caravaggio's Calling of Saint Matthew beside Matthew 9 |
| `06-sermon-writing.png` | Write a sermon beside the passage, with its series, dates and verses |
| `07-reading-mode-dark.png` | Reading mode hides everything but the text |
| `08-today.png` | The Today page on Christmas Day: the psalms, lessons and collect from the Book of Common Prayer |
| `09-scripture-in-stone.png` | Scripture in Stone: the Ishtar Gate of Babylon beside Daniel 1 |
| `10-hymnal.png` | The hymnal: Abide with Me, with its tune above the words |
| `11-book-of-generations.png` | The Book of Generations: the whole line from Adam to Jesus, and the families that leave it |
| `12-order-of-service.png` | An order of service: the reading is on the other screen, and the sermon's first slide comes next |
