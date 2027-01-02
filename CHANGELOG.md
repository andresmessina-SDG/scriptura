# Changelog

All notable changes to Scriptura. Format roughly follows
[Keep a Changelog](https://keepachangelog.com/). Versioning is
semver-ish — 0.x was the pre-Flathub testing track.

## [Unreleased]

### Changed
- **The app opens sooner**, by about a fifth on a warm start: its fonts are read once and remembered, not at every start.
- Slides are made faster, most of all with two Bibles side by side or a verse to a slide.
- The Module Manager puts a tab's updates at the top, above the curated packs, and gives each licence in short and in the app's language; a module's details now give its full terms.
- **Interlinear:** the words of a line stand level however much hangs under each, a verse number stays with its verse, and a psalm's title has its own line.
- Hebrew endings are joined to their word ("sisters-my"), and what English leaves out is no longer printed in angle brackets.
- A right click or a long press on an interlinear word opens a menu: look up each of its Strong's numbers, find it elsewhere, copy the word or the verse. The arrow keys walk the words, and a press on a verse number chooses the verse.
- In the other Testament, an interlinear offers to open or download the one that covers it. Aramaic is named as such.
- **Books:** a chapter known only by its number shows its own title too ("Chapter I: Of the Holy Scripture"), on the page, in the contents, in the header and in search results.
- **A book's contents** fold: the part you are in is open, the rest are one press away, and a field at the top finds a section by name.
- Each section of a book ends with a link to the next. Alt+Left and Alt+Right turn its sections, and Back and Forward return to the sections you visited.
- Text copied from a book carries the book, its author and the section. A right click in a book copies the paragraph or the selection, or looks up a word.
- Every book goes by its name, where many had shown a code such as JCRHoliness. The two older editions of books the Classics also hold say "CrossWire edition".
- In a narrow window the find bar's buttons go under the field, and a book's search results have more room.
- Three Bibles that CrossWire lists as "Cults / Unorthodox / Questionable Material" no longer appear while you browse the Module Manager. Search for one by name and it is there, under that heading.

### Fixed
- The window no longer stalls for a second or more at the first start after the cross-references are downloaded.
- Gospel Harmony's previous and next buttons now have names a screen reader can speak.
- Packs with an update are listed under the Module Manager's updates, where only the count on the tab had included them, and Update All takes them too.
- The lists of Bibles and screens in the Order of Service show each name whole.
- **The interlinears had 355 words missing**, whole verses among them, where the source counts verses in another way: Romans 16:25–27, 2 Corinthians 13:14 and Psalm titles are back. Update them in the Module Manager.
- Mark 16:9–20 and John 7:53–8:11 show in the Greek interlinear without the Variants chip, in the double brackets Nestle-Aland prints. A verse only other editions have says so.
- An interlinear download that stops short is refused; it used to install with books missing.
- Turning a line on or off, or resizing the window, keeps the place on the page, and the lexicon no longer opens over the word pressed.
- **A book kept open while you read a Bible in the same pane** comes back at the line you left, not at the top.
- **Lists, tables and poems in books** have a line for each item; in twelve books they ran together.
- **Over 36,000 more references in books are links**: those to several verses or a whole chapter, those in older spellings, and a book's links to its own sections.
- The Imitation of Christ, the Summa and The Dolorous Passion number the Psalms as the Latin Bible does; their links now open the psalm they mean.
- A section of a book that can't be read says so and stays your place; the app used to go to the preface.
- A search in a book finds "God's" however the apostrophe is typed.
- Stray code at the end of two of the Institutes' books is gone, and four letters in The Dolorous Passion are right again.
- Hebrew words such as "to him" no longer open an empty lexicon entry, and two other readings of one Greek word are shown apart.

## [1.19.0] — 2026-12-29

### Added
- **The Hymnal in Russian**: the 508 hymns of Гусли, Ivan Prokhanov's hymnal (1911), among them «Известна мне церковь живая» and «Благодатная скала». Choose Русский above the list; the app opens in its own language. They have words and no tune, in today's spelling, each with the Bible line the book sets over it.

### Changed
- **Large Text reaches the whole of Today**, the Hymnal's lists, the listening pill and the presenter's clock, whose sizes had stayed fixed. The paper circles in Appearance and the welcome pages grow with it, and the welcome pages scroll where they do not fit.
- **Small grey text is darker** on Today, in the Hymnal and on the listening pill, and High Contrast now covers all three.
- **Search results open near the word you searched for**, with the matches in bold.
- **The Module Manager** marks installed packs "Installed", searches its pinned rows with the rest, and asks about a metered connection once for Update All.
- **Export passage** names the passage and the translation it will save.
- **Tags that differ only by capitals** (Faith, faith) are one tag in the filter and the tag manager. Your notes keep the spelling you gave them.

### Fixed
- **The ESV's paragraphs**: its prose ran on without a break, and in places two sentences met with no space ("in Asia:Grace to you").
- **A jump to a verse** lit a commentary's whole section; it now lights the heading.
- **Over a chart, a creed or another page without chapters**, the header no longer offers reading tools that do nothing, nor a title that opens nothing.
- **An open Hymnal follows** a change of paper, font or size.
- **Annotations**: the filters fit their panel in Russian, the filter button shows when a hidden filter is on, and a narrow window keeps the list until you open an entry.
- **The text size** in Appearance shows its fraction (13.4, where it said 13).
- **Misprints in the Hymnal**: some 70 English hymns, many of them by Isaac Watts, had words misread from the old page ("kiufe" for "knife"), a lost word or a stray mark. In some 30 Spanish hymns an exclamation did not open, or a line was damaged.

## [1.18.0] — 2026-12-28

### Added
- **The Hymnal has 762 more hymns**, 2,178 in all: 389 from the Evangelical Lutheran Hymn-Book (1927), 367 from The Otterbein Hymnal (1892), and six well-known ones, such as "Onward, Christian Soldiers" and "Before the Throne of God Above", each from an old printing. They have words and no tune.
- **The Hymnal in Spanish**: 530 hymns from El Nuevo Himnario Evangélico (1914) and the Spanish Christian Church's Himnario (1878), among them "Castillo fuerte es nuestro Dios" and "¡Noche de paz, noche de amor!". Choose English or Español above the list; the app opens in its own language. They have words and no tune, and the accents of today's spelling.
- **The Hymnal's search looks further**: a season or subject (Christmas), a Bible passage (Romans 8), a tune (Nicaea), any words of a hymn (wretch like me), or words from different places (newton grace). Each row says why it was found.
- **With a tune**, beside the count, lists only the hymns with a melody.
- **Voices of the Church can be searched**, by words, by writer, or both. A result opens the verse with that voice first.
- **A card for each writer**: press a name to see when the writer lived, in which tradition, a link to read more, and the rest of what the writer says on this book.
- **Verse references inside a quotation open the verse**, and show it when you pause on one.
- **Previous and next verse with voices**, and on a verse that has none, the nearest that have.
- **A line of the centuries** over the voices of a verse. Press a mark to go to its writer.
- A writer the church condemned or cut off, such as Novatian, has a line that says so.
- **Your church's songs in an order of service.** Paste a whole song, from SongSelect or anywhere else. Its title, the names of its parts, the order sung and the copyright are sorted out, and only the words go on the slides. A song is kept, and typing its name or some of its words finds it another Sunday.
- **More to put in an order**: a line with no slide, such as a prayer or the offering, and a countdown to the time you begin. Words of your own can be bold, a heading or a list.
- **Layouts for slides**, chosen by how they look: a title, a section, one point, a heading with text or a list, two columns, a large number, a quotation, a picture with words beside it, or a point over its verse. The menu beside the typing line shows them all, and a form with only the lines a layout needs has its slide beside it as you type.
- **Layout**, over an item's slides, shows your own words in each layout it can have. A passage can be centred, start with its reference, stand beside a picture, or have its second Bible under the first; a hymn or song can have two verses on a slide. One switch gives every passage, or every hymn and song, the same.
- **Connect a phone**, such as the preacher's. From the order's menu, a phone or tablet on the same Wi-Fi can show the slide on the screen, the next one, the notes and the clock. Scan the QR code, or type the address and the code on your screen. The phone can move the slides only if you allow it. A phone that has joined stays joined: it finds its way back by itself after a lost Wi-Fi, or a window closed by mistake.
- **Slides from a sermon come with layouts**: a title slide, a section for each heading, and a heading with its passage under it as one slide. The list shows a small picture of each.
- **Preach from your phone.** Slides made from a sermon keep its words with them. A connected phone shows what to say while each slide is up, large enough to read, and so does the leader's window. The room does not see them, and saving the order as a file asks before it puts them in.
- **Carry on after a crash.** If the app or the computer stops in the middle of a service, one press at the next start goes back to the same slide.
- **A backup you save holds your church's own pictures**, those shown in an order of service and the one on W, so they come back on another computer.
- **Words over a picture.** A painting or a photograph can fill the slide behind a passage, or behind a heading of your own. It is darkened just as far as the words need to be read. The Layout menu says which part of a tall one shows.
- **Three more looks**, Dusk, Olive and Wine. The look menu shows your own slide in each of the six.
- **Undo** (Ctrl+Z) for every change to an order.
- **Name the Bible with the passage**: "John 3:16 ESV". "3:16b", "8:28ff" and "Genesis 1-2" are understood too, and one step changes the Bible, or adds a second, for every passage of an order.
- **Show slides in a window**, to share in a call or stream.
- **Slides that move on by themselves** and go round until you press Next, for announcements before the service.
- **A note for the leader** on any item, and **Skip this time** to pass over one without taking it out.
- **A picture of your own on W**, such as the church's mark, while the room waits.

### Changed
- The Hymnal opens where you left it, with the cursor in the search. Esc clears a search before it closes the window.
- A hymn's season or subject is named in Spanish and Russian.
- In a narrow window the Hymnal's list shows the author, under the title.
- **The Voices data has grown by half**, to 127,770 quotations, and covers Tobit, Wisdom, Sirach, Maccabees and the other extra books. Update it from the Module Manager. About 9,500 quotations with no link to where the English came from are left out, and with them all of Pelagius.
- **The Voices page is redrawn.** Each writer is named once, with further voices folded under the first, so every tradition shows from the start. Two menus take the place of the rows of pills, and the tradition you choose stays as you move from verse to verse.
- Dates say what they are: "died 430" where that is confirmed, and "c." where it is not. A copied quotation has the date by the writer and not by the work.
- A comment on a longer passage names the passage, on the page and when copied, and comes after those on your own verse.
- A new translation that names no translator is marked.
- The computer does not go to sleep while you present.
- **A clearer presentation window.** An empty order opens on the slides you can begin with. Next is the largest button, Black and Empty have their names on them, and the window says so when the room sees a black or empty screen. The clock is large and always in the same corner, long notes use all the room there is, and the buttons stay in sight in a small window.
- Slides are set with more care: larger lists with room between their lines, a touch of colour in rules and quotation marks, a softer red for the words of Jesus, printed apostrophes, and no word left alone on a last line.
- Slides fade from one to the next. A switch in the look menu turns that off.
- The leader sees which slide of how many is on the screen.
- In an order of service, Enter on a word such as "Welcome" adds that word, and not a hymn that has it in its name.

### Fixed
- Saving slides with a picture as a PDF could close the app.
- Letters typed as the Hymnal opened could be lost, or press a button.
- 29 hymns had lines that broke in the middle of a phrase.
- A copied hymn left out who translated it.
- A hymn chosen right after going back to the Hymnal's list did not open.
- Twelve Olney hymns were listed as "Another". They now go by their first line.
- The short names of the books work where you type a reference. In Russian «Ин 3:16» went to Joshua, «Ис 53» to Exodus, and «Мф» and «1 Кор» nowhere; in Spanish «Mc», «Lc», «Hch» and «Stg» found nothing.
- The Tab key stopped at the first quotation in Voices of the Church, and in Scripture in Stone. It goes on, and Ctrl+C copies what you select.
- A new verse opened partway down the list of voices.
- The details panel said that every quotation was in the public domain.
- While presenting, a clicker did nothing when the sermon view or the reading page was in front.
- Taking the item on the screen out of the order showed the room the next one. It stays until you move on.
- Closing a window while presenting ended it at once, and so did one press of Esc with a second screen. Now a window asks, and Esc has to be pressed twice.
- A passage could not be changed to one that runs into the next chapter.
- "Song of Songs" finds the book where you type a reference.
- On GNOME's newest toolkit, chosen rows, tags and outlines could be black or grey instead of the accent colour.

## [1.17.0] — 2026-12-27

### Added
- **An order of service**: put passages, hymns, creeds, the day's readings, pictures and words of your own in an order and show them one after the other. Type a reference or a hymn's name to add it, or a list such as "John 3:16-18; Romans 5:8". Drag to move an item, and keep as many orders as you like. It opens with Shift+F5, and Ctrl+Shift+O adds the passage you are reading.
- **A window for the leader**: with a second screen you see this slide, the next, the clock and the whole order, while the room sees only the slide. An item can be added while you present, and the screen does not change.
- **Two translations on one slide**, side by side, with P for one or both.
- **Slides made from a sermon**: its title, its headings and the passages it names. Hymns and pictures have a button that adds them to the order too.
- **An order can be saved as a PDF** of its slides, or as a file that opens on another computer with its pictures.
- **Your own reading plan**, from any books, dates and days off, and **M'Cheyne's Calendar**.
- **Two reading plans at once.** One can be put away and taken up again.
- **Bookmarks keep more than verses**: chapters, and pages of books, dictionaries, creeds, the Harmony and devotionals. A bookmark can be named or moved, and a ribbon stands beside a bookmarked verse.
- **Dictionaries open as pages**, with their headings, a search, a Back button and the same heading in your other dictionaries. References and "See" entries can be pressed.
- **Brown-Driver-Briggs in outline**, a Hebrew lexicon to download, and a list of every verse in the Bible that has a word.
- **The Bible Family Tree zooms** from 80% to 140%, and has ten more Bibles, 136 in all.
- **Tyndale's dictionary** is in the fuller English set of the welcome page.
- **A creed can be copied** with one button, and an account in the Harmony with its reference.

### Changed
- **Slides are drawn anew.** Text grows to fill the slide, a long verse is split between slides, and there are three looks, with a choice of typeface and size. F5 opens at the verse you are reading and runs on through the book. B makes the screen black, V shows one verse, N adds the next, and a number goes to that verse.
- **Each reading plan has its own page** in the menu, with a month to move through by mouse or keys. Days are even in reading time, where they were cut by counting chapters; a plan you have begun keeps its days. Missed days can be carried on from or marked read, and a day half read opens where you left it.
- **Listen on Today reads the day's chapters** in order. The separate Daily Strength stream is gone.
- **The bookmark list** (Ctrl+B) shows the first words of each verse, sorts by newest or by Bible order, and stays open when you remove one.
- **The word popover** shows the opening of a dictionary's article and a button to the whole.
- **The lexicon panel is larger**, works from the keyboard, and Back keeps your place. The full Liddell-Scott-Jones is set out by sense.
- **Grammar in Spanish and Russian**: the form of each Greek and Hebrew word is named in your language.
- **The Bible Family Tree's Card, list and Read are rebuilt**: the line of descent has its years, the names stay above the drawing as it scrolls, and the list opens at the Bible you are reading.
- **Faster**: the app opens sooner, Psalm 119 shows in half the time, Scripture in Stone opens in a fifth of a second where it took one and a half, a Bible is made ready to search about four times as fast, and typing in the Hymnal keeps up.

### Fixed
- **Verses stand beside the right verse** in Bibles with another numbering. 1,717 verses of the Hebrew Bible, 159 of the old Reina-Valera and 32 of the Russian Synodal were out of place beside the King James. The search indexes of these Bibles are built again once.
- **The grammar of Hebrew and Greek words.** One Hebrew word in four had a wrong or incomplete one, and Greek future passives and pronouns were misread.
- **Dodson's Greek lexicon** never loaded, and four Greek entries were missing.
- **Dictionaries find the right article** for possessives, peoples, joined headings and old spellings. Of several people with one name, the one your chapter speaks of comes first.
- **A Hebrew Bible says when it has no New Testament**, where it showed Genesis under the name of John.
- **Hebrew Bibles with chant marks** are found in search as the page shows them, and the Orthodox Jewish Bible can be searched at all.
- **Facts in the Bible Family Tree, the Creeds and the Harmony.** "Two sources agree" now needs two separate publishers. All eleven verses the Revised Version leaves out are shown, each with a note, and only Robertson's own words carry his name.
- **The chosen line of a creed stays in view**, and changing the Bible in the Harmony keeps your place.
- **Your files are safer.** A file that cannot be read is set aside before a save writes over it, open notes are saved when the computer shuts down during a download, and a note stays with the chapter it was opened on.
- **The app no longer crashes** when the page changes with the pointer on a button in the text, or on a damaged lexicon file.
- **Poetry in the English Standard Version** keeps its words apart on a slide.

## [1.16.1] — 2026-12-26

### Fixed
- **Spurgeon's *Morning and Evening* shows every word.** On 9 days a paragraph of the text was taken for a heading and lost, 26 December among them, and the 137 hymn stanzas he quotes were left out all year. Italics, small capitals and the links inside the text are back too, and each reading has its own title, where 12 days said "Part 1, Part 2, Part 3".
- **Bible text that was missing.** Some Bibles file the last words of a verse where a heading goes, or set a tag around them wrongly, and Scriptura left them out: 66 verses of the Berean Standard Bible, most in 1 Chronicles and Joshua, seven of La Biblia de las Américas, four of the Nueva Biblia de las Américas, and one near the start of 116 psalms in the German Menge Bible. They are back, and search finds them.
- **Today quotes the right verse of the evening reading** on those days.
- **Bibles from eBible.org read cleanly.** Stray codes stood in the text: "mo" in 233 verses of the Berean, "i1" in the World English Bible, `strong="H4210"` in the psalm titles of the King James and the headings of the Easy-to-Read. The speakers in the Song of Solomon ran into the verses, and where two headings met only the last was kept. Press Update beside the Bible in the Module Manager to get the clean text.
- **Headings stand above the verse in eBible Bibles**, not between its number and its words, and the large first letter falls on the Scripture. They can be hidden, like those of other Bibles.
- **Short comments are shown.** Notes under 20 characters were skipped: 81 in Abbott, such as "Mocked; deceived.", and 785 in the Treasury of Scripture Knowledge.
- **Hebrew letters and lost headings.** The letters of Psalm 119 show in the Berean, and those of Lamentations in the Biblia Platense. The Song of Solomon has all its headings in La Biblia de las Américas and the Nueva Biblia de las Américas, each above the verse it heads, and Habakkuk 3 has its closing line in the American Standard Version.

## [1.16.0] — 2026-12-26

### Added
- **More than 500 new pictures in Scripture in Art**: paintings, old prints, Doré and Schnorr plates the lists lacked, the tabernacle and the temples, and scenes by Tissot. 625 of the 1,189 chapters now have a picture. They come with the new picture pack: press Update beside Scripture in Art in the Module Manager.
- **104 older photographs of the Holy Land**, from the Matson Collection at the Library of Congress, at the verses that name their places. Captions say where a site is traditional, or a building later than the text.
- **Four maps of Paul's journeys**, by their ancient or present-day names.
- **Contents in Scripture in Art**: every picture in Bible order, by book, kind or artist.
- **Four objects in Scripture in Stone**: the Flood Tablet, the rations of Jehoiachin, the Gallio inscription and the Galilee boat.
- **The Book of Generations opens on a map** of the whole line from Adam to Jesus, and each branch opens its page. New pages: the nations of Genesis 10, Terah's house, Levi and the priests, and David's house with his sons and the kings of Judah. Cain's line stands beside Seth's.
- **Press a name for a small card**: what the name means, father, mother, marriage and children with a verse for each, and the other charts that draw the person.
- **The lives of Genesis 11** on one axis beside those of Genesis 5, by the Hebrew's numbers or the Septuagint's. Abraham is drawn twice, for his birth can be reckoned two ways.
- **Two more questions with their old answers**: the curse on Jeconiah, and who Zerubbabel's father was.
- **Print a page's charts** with Ctrl+P or the button above them.
- **The charts work from the keyboard**: arrows go from name to name, Enter opens one.

### Changed
- **Scripture in Art puts the closest picture first and large**, with other kinds small below it. A verse with no picture shows the chapter's, or the nearest before and after. Where puts places before maps and satellite views last, and the tab you choose stays from verse to verse. The enlarged view has the full credit, the source page, and Previous and Next.
- **Better scans** for more than 80 pictures, and some 260 lost a mount, margin, caption or watermark. French titles are in English.
- **Scripture in Stone is rebuilt**: its first page shows the eleven chapters, each with a photograph, and it opens at the object for the chapter beside it, or where you left it. Photographs keep their own shape and zoom with the wheel, a pinch or the keys. Its verses come from the Bible beside the page, a verse with several objects lists them, and the map and timeline work from the keyboard. Its quotations are translated into Spanish and Russian.
- **Every name in a list is printed.** Long runs were folded away; now they stand in columns, numbered as Matthew counts them, with his third set of 13 marked.
- **Names in the form modern Bibles use**, with the King James spelling beneath where it differs.
- **The Book of Generations opens at the chart for the chapter beside it**, or else where you left it.
- **Charts fit half a window**, and their small print is darker.

### Fixed
- **Links to Scripture in Stone open the right object.** A verse mark, a map pin, a See also name or a line in Contents missed for 51 of 56 objects, since 1.14.0.
- **Wrong pictures and statements in Scripture in Stone**: Arad, Megiddo, Shishak and Pilate showed another subject, and several dates and descriptions were wrong.
- **Engravings no longer show waves.** Large pictures are drawn at the exact size they have on screen.
- **2 Kings 15 to 19 no longer freezes** beside Scripture in Art in English, where one map claimed to be 46,995 px wide.
- **Pictures that stood twice are gone**, 24 of them, and Obadiah and Micah show their own prophet.
- **An enlarged picture leaves memory when you close it**, in Scripture in Art and Scripture in Stone. Each one stayed, about 3 MB.
- **Double-clicking a name no longer gives another man's family**: Joseph in Acts 1 is not Mary's husband, and Judah the kingdom is not Judah the man. Where the app cannot tell, it says nothing.
- **Jesus is given one parent, Mary**, and is "son, as was supposed, of Joseph" (Luke 3:23). Joseph is one man in both lists.

## [1.15.0] — 2026-12-25

### Changed
- **One paper for every page**: The Creeds, Scripture in Stone, Scripture in Art, Voices of the Church, the Book of Generations, the Bible Family Tree, the Gospel Harmony, the lexicon and the cross-reference tray sit on the paper you read on, where they stood on grey. A custom paper too close to the text's colour for small print keeps those pages on the default one.
- **A quieter header**: its buttons are 34 px, as they were meant to be, where they drew 42, and the pages gain the 6 px. A reading tool that is off now looks lighter than one that is on.
- **Less bold**: cross-reference chips are in medium weight and the study menu's rows in regular.
- **Text beside the Bible looks as large as the Bible**: Scripture in Stone, the Book of Generations, The Creeds, Voices of the Church, footnotes and your notes are sized by the height of their letters, in whatever font you read in. At the same point size they stood up to a sixth smaller.
- **Bible words take your font everywhere**: the Gospel Harmony, Compare, the Bible Family Tree's Read view, the verses in The Creeds and Scripture in Stone, and the verse shown from a Strong's entry use the font you chose. The Harmony, The Creeds and Scripture in Stone take its size and line spacing too.
- **What you look up or write grows with the reading size**, more gently: definitions, the interlinear, Compare, the Read view, captions in Scripture in Stone, the journal, sermons and notes. They stayed at one size. The interlinear keeps its place as it grows, and its Greek and Hebrew are never smaller than the Bible beside them.
- **Writing fonts are evened out**, so changing the font no longer changes how large your writing looks.
- **Icons that say what they mean**: module details have an ⓘ where they had a light bulb, Share an arrow leaving a tray, and importing a module an open folder. Bookmarks use a ribbon throughout, with a bin to remove one. Annotations is a highlighter, tags look like tags, and the Scripture in Stone amphora has its handles.
- **Resource pages open alike**: Scripture in Art has the round page switch the others have, on one line with the verse; the first row stands at one height on every page, and the Book of Generations sets its titles in the serif.
- **Tags offered in a note are your own**, the most used first. They were web search phrases, so John 3:16 offered "feng shui". The OpenBible Topics download that held them is gone.
- **One name for each resource**: Voices of the Church and Scripture in Art are called that in the Module Manager and in Export too.
- **Clearer small text**: blue words use the desktop's darker blue, and grey ones are darker in Annotations, Modules, Welcome, the interlinear and Voices of the Church.
- **Curled quote marks** in Voices of the Church, Scripture in Stone, the Book of Generations and The Creeds.
- **The timeline of finds** opens only as tall as its dots, and on the welcome page "Detected" stands beside the language's name.
- **Sharper small icons**: Justified, Timeline and Sermons no longer blur, and The Book of Generations, the Bible Family Tree and Voices of the Church are as strong as the icons beside them.
- **Menus share one look**: one weight, one left edge, a check for what is on, and names a screen reader can say. In a narrow window the ⋮ menu shows which tools are on and which pane is in view.
- **Reset progress and Catch up can be undone**, from a message in the menu.
- **Lists in reading order**: Search puts Bibles first, and lists sort by the name you see. The Module Manager names languages it listed by code, and Recent leaves out the chapter on screen.

### Fixed
- **Verse numbers that open a paragraph line up** with the edge of the text. Each stood 5 to 10 px in, by a different amount once justified.
- **Greek and Hebrew match the text around them**. Beside EB Garamond they stood about a quarter too tall.
- **Headings that wrap are not stretched** when the text is justified.
- **Every button in a page's toolbar fits** at any width; below 424 px the last was cut off. The "…" button now comes last, so the others stay in place from one Bible to the next.
- **A page's header comes back when you scroll up**: after a quick turn, or when the turn ended at the top of the chapter, it could stay hidden until you went down and up again.
- **The interlinear grows with Large Text**, where it stayed at its smallest size.
- **Voices of the Church, Scripture in Art and the interlinear open at the verse you picked**, where they opened at verse 1.
- **Presentation sets LORD in small capitals** when the reading page does.
- **A change between light and dark reaches an open journal entry and Presentation**: list numbers stayed black on black, and Presentation kept its old page.
- **The search chart shows every section**, where the last ones were cut off.
- **The map of finds** no longer draws its dots over "Jerusalem".
- **Tabs and labels**: at Large Text the Module Manager's tabs and the Annotations window fit; in a narrow pane so do the tabs of The Creeds and the Harmony; and the Harmony's "Eusebius" and "Robertson" are in Spanish and Russian.
- **Messages no longer cover the listening controls**: they appear above them.
- **Verse numbers in Matthew Henry**: some 1,700 stood full size in the passage printed before his notes, and are now small and raised like the rest.
- **Strong's entries open flush**: most had lines starting with a stray space.
- **Search looks like the menu**: the same white, and one margin down its side. The Appearance sliders start and end together.
- **Small labels are darker in light mode**: the counts and line numbers in The Creeds, the menu's Reading Plan, and the tray's caption.
- **The lexicon's small labels grow with Large Text**: "This book", "Whole Bible", "Frequency" and "Full LSJ entry" stayed at their smallest size. Where the larger row has no room, "Frequency" goes to a second line, and the page keeps its width.
- **The lexicon's definition keeps its width**: after the window had been narrow and was widened again, the definition stayed in a strip about half as wide as before.
- **Today keeps up with the day**: left open overnight, or from morning into evening, it showed the old day until the next launch. It now turns when you come back to the window.
- **Today's small faults**: the red initial on the card follows a change between light and dark; adding Daily Light or the Douay-Rheims says so when it fails, and the second shows that it is under way; the "Add Daily Light" button no longer stands alone under the catechism when its section has no room; and after a change from the Roman calendar the Lord's Day psalm opens in your own Bible.
- **Commentaries are set as paragraphs**: the blank gap under each verse heading is gone, paragraphs open flush, and half a line parts them, as in Bibles and books. A section heading sits on the paragraph it titles. Stray spaces before punctuation ("the Lord .") are closed, sentences the module runs together ("to death.2. But") are parted, and table cells no longer join. "Verse 1" above each note now follows the interface language.
- **Letters and line ends in some commentaries**: the Dutch Kanttekeningen, Robertson's Word Pictures, the Treasury of David and Luther show their accented letters, quote marks and dashes ("Israël") where a box stood. The Fourfold Gospel no longer breaks its lines in the middle of a sentence.
- **References in six more commentaries open the passage**: in Barnes, the Treasury of Scripture Knowledge, the Dutch Kanttekeningen, the People's New Testament, the Geneva notes and the Family Bible Notes a verse reference was plain text. Each is now a link, as in the others.
- **References in Clarke, Scofield, Luther and Calvin open the passage**: many of their links, and all of Scofield's, did nothing when clicked, as these modules write a reference's target in their own way. A reference to a book outside the 66, which the app cannot open from a commentary, is no longer drawn as a link.
- **Wrong links in Matthew Henry, Jamieson-Fausset-Brown, Robertson and the Treasury of David**: some 2,300 opened another passage than the one they print. In the notes on Lamentations 1, "v. 12" opened chapter 2; in "1Pe 1:11, 12" the "12" opened 1 Corinthians; Robertson's "De 22:23f" opened Deuteronomy 23. These now open the passage they print, and a name that only stands before a verse number ("in Dan. 30 And this thing") is no longer a link.
- **The Fourfold Gospel without its codes**: references read "Mr 14:3" and open the passage, where the page showed "#Mr 14:3|", and Greek words are in italic without the marks round them. The words of the verse are in bold, and its italics show; Darby's notes gain their italics too. Copied text, exports and search results are clean too.
- **Added words in Young's Literal Translation and the Russian RusVZh** are in italic, as in the KJV: "the light that *it is* good". They looked like the rest of the text before.
- **Young's Literal Translation in paragraphs**: each chapter ran on as one block. Its own paragraph breaks now show, as in the other Bibles.
- **Menus from the keyboard**: they open with the first row or the current one in focus, and an arrow key no longer chooses a Bible Family Tree filter. A cross-reference's menu opens by long press, Menu and Shift+F10.
- **Long choices show whole** in Preferences and Export: in Spanish and Russian both Orthodox calendars read the same.
- **Closing the app while the module list refreshes** keeps the old list. A partial one took its place, and modules went missing from it.

## [1.14.1] — 2026-12-17

### Fixed
- **Today keeps its title when a long card scrolls**: when the card was too long to fit even without its second section, the title shrank to its smallest size, the margins tightened and the weekday strip hid, and the card scrolled anyway. The title and margins are now given back and the card scrolls inside itself, as before 1.14.0.

## [1.14.0] — 2026-12-17

### Changed
- **Today, printed like a prayer book**: the reader's ink and one rubric red, a red headpiece, and at wide widths the day's name in italic over the date in the margin. Begin, Listen and Write stand together as doors under the day's reading (Begin above the other two on a narrow pane). A card for prayer holds the day's collect when a church calendar is chosen, and Daily Light on the Daily Path otherwise, morning or evening by the clock; it scrolls inside itself with faded edges, and on a short window it gives way before the title does. The opening verse and the "halfway" line are gone, and the header keeps only the menu, back, forward, search and the window's controls while Today is up.
- **A Baptist tradition for Today**: Preferences' "Church calendar" is now "Tradition", with Baptist (1689) beside the four calendars. It keeps the week rather than the church year: seven letters with the Lord's Day in red and a line saying when it comes, and the Baptist Catechism (1695, from the EEBO-TCP transcription) one question a week, turning on the Lord's Day and starting at the first question the week it is chosen. Each answer carries its 1695 proofs as links to the verses. On the Lord's Day the plan steps aside for "The Lord's Day" with Psalm 118:24, a door to Psalm 92 and one for sermon notes, and the card opens on the Second London Confession 22.7 with the week's new question under it.
- **Morning and Evening Prayer on Today**: with the Anglican (BCP) tradition the day's office takes the title, Morning Prayer until four and Evening Prayer after: the 1662 Psalter's psalms for the day of the month (Proper Psalms on the six days that have them), with the day's two lessons from the 1871 Table of Lessons as links under them. Sundays and the moveable holy days read their own lessons by the table's rules. The table was checked cell by cell against a 1910 Prayer Book, which put right 42 cells of the online transcription. Lessons from the Apocrypha are read as appointed, marked as such, and open in the KJV with Apocrypha when it is installed. Begin opens the first psalm, and a running plan stays on the line below.
- **The Mass on Today**: with the Roman (traditional) calendar the day's Mass takes the title: its Gospel, with the Epistle under it and a door to read the Gospel. The readings are the Roman Missal's under the rubrics of 1960 (from Divinum Officium, MIT): the Sundays, Lent and Passiontide, Ember days, the octaves of Easter and Pentecost, and the principal feasts; any other weekday reads its Sunday's Mass, as the rubrics have it for a feria, and Good Friday and Holy Saturday, which have none, keep the plan. They open in the Douay-Rheims when it is installed, and an English page offers to add it.
- **The Divine Liturgy on Today**: with either Orthodox calendar the day's Liturgy takes the title: its Gospel, with the Epistles under it, a second Gospel (a saint's or feast's) after "Also", and a door to read the Gospel. The readings come from Orthocal (MIT), run once for the table in `data/lectionary/orthodox.json`: the Greek Archdiocese's practice on the civil calendar for Orthodox, the Slavic practice with the date read on the Julian calendar for Old Calendar. A day with no Liturgy, or a year past the table, keeps the plan.
- **Daily Light in the English starting library**: every English tier now installs Daily Light on the Daily Path (public domain, Scripture only). A reader with no devotional sees a one-click "Add Daily Light" on Today.

- **The Today card fits whole**: the card no longer scrolls inside itself while the page can give room another way. Its second section (Daily Light under the catechism) goes first, then the title steps down and the margins tighten; the card scrolls last. On the Lord's Day the second section is the week's catechism question, which stays.
- **Orthodox Sundays about Nativity and Theophany** carry their own names (the Forefathers, before and after the Nativity, before and after Theophany), read from the fixed date on either calendar. Their troparion still follows the count of Sundays after Pentecost.
- **Startup**: the window presents about 174 ms (20%) sooner and uses about 12.6 MB less memory. Heavy dialogs and readers load on first use, the pane's card readers and the lexicon build when first shown, and Today's antiphon reads a single verse.
- **Panes resize in proportion**: the main split and the lexicon splits keep their ratio as the window resizes, step keyboard nudges from the visible ratio, and reset on a double-click of the divider. Narrow and half-screen windows no longer overflow (the date bar, the menu sidebar, Interlinear's chips, Creeds' medium mode).
- **Scripture in Stone opens without stalling**: off-screen plates are light shells that fill in as they scroll into view, and photographs decode off the main thread into a shared cache. This removes the 570 ms stall on opening and the long frames while resizing.

### Fixed
- **Today opens faster**: its drawn ground is kept on disk as raw pixels, so the page no longer spends 40–54 ms drawing it before the first frame; it reads back in a few ms.

## [1.13.0] — 2026-12-09

### Added
- **The Hymnal**: a built-in hymnbook of 1,416 hymns from the Open Hymnal Project (346, with words and tune names), Isaac Watts's Psalms and Hymns (722), and Olney Hymns (348), opened from the main menu. Search by title, first line, author, or translator; browse by hanging-letter index and A–Z strip; preview opening tune bars on hover or keyboard focus; read in multi-column serif pages with gilt-edge page turns and Scripture reference links back to the reader.
- **Engraved hymn melodies**: 343 public-domain Open Hymnal melodies engraved directly on Cairo using Bravura vector outlines (OFL), with opening bars on the hymn leaf and full melody view (`M` or the note button) setting every stanza aligned under its notes.
- **Sermon delivery & writing tools**: the delivery view now opens with the series, title, and big idea at the top; press `C` to switch the clock between elapsed time and time of day, or `+`/`-` to set a countdown timer. Added "Duplicate this sermon" (copies idea, body, passages, tags, and series name without preaching dates or part number).
- **Reference checks & commentary quoting**: invalid Bible references in journal entries and sermons are underlined as errors and explain what is missing when clicked (only flagged when no SWORD versification holds the verse). Adding a commentary quote or a voice from Voices of the Church into a sermon now quotes only the selected commentary text and carries full source attribution.

### Changed
- **Today page fit**: the Today page re-fits after asynchronous antiphon, epigraph, and audio arrivals, drops duplicate wide-mode headpiece margins, and steps through a 4px vertical spacing ladder on long reading days and collects so the page stays unscrollable.
- **Commentary panes**: notes spanning multiple verses now appear once in Copy, Export, and Print and cite their full verse span when added to a sermon. Verse links inserted into sermons use app numbering so shifted versifications open on the exact verse quoted. The Share menu hides image cards in commentary panes.
- **App-wide performance**: faster melody layout (shared phrase tables, direct piecewise-linear system stretch), faster canvas redraws in the Bible Family Tree, Scripture in Stone, Biblical Imagery, and Creeds, lazy line/filter building in Module Manager and Module Picker, cached layout and SQLite reads in Interlinear and Lexicon, faster case-sensitive and pane search, cached TextTags and unchanged-theme skipping in the writing editors, single-fsync note+tag saves and batched multi-file journal imports, single-query chapter lookups for Voices exports, and single-layout fitting for verse cards.

### Fixed
- **Hymnal**: fixed Space handling on focused buttons/edges, scrolling on overflowing single-page hymns, End key navigation, Open Hymnal credit parsing (`openhymnal:281`, `334`, `140`, `30`, `150`), stanza-specific ties/slurs across system breaks, and singleton signal/CSS cleanup.
- **Gospel Harmony, Creeds & Family Tree**: applied initial reading font sizes on first build, synced visible Harmony panes on Bible switches, preserved multi-Gospel same-verse margin signs, moved per-cell/per-label StyleContext providers to scoped display CssProviders, guarded Ctrl/Alt shortcuts, and cleaned up frame-clock, animation, idle, and task leaks on unmap/unrealize.
- **Delivery & Presentation**: stopped the 1-second delivery clock on close/unrealize, fixed `Ctrl+C` in delivery view, avoided double parallel fits in Presentation mode, guarded eBible chapter titles, and cancelled in-flight loads when leaving presentation mode.
- **Audio, Interlinear, Lexicon & Search**: hardened GStreamer pipeline teardown and stopped paused position ticks, sped up MPRIS D-Bus updates, fixed dynamic TextTagTable growth in LexiconPanel, cancelled in-flight searches/spinners/peeks on clear or unrealize, and guarded indexing status callbacks by generation.
- **Module Manager, Writing & Voices/Export**: pruned detached row/job references in Module Manager, ran idempotent editor/window teardown from both `close-request` and `destroy()` on AnnotationsWindow, guarded async HTML paste with a cancellable, cancelled pending find/regroup/copy/compare/topic timers and tasks on close, locked lazy catena author-name loading, wrote exports and verse cards atomically, and guarded missing backup folders and oversized first print lines.

## [1.12.0] — 2026-11-12

### Added
- A book part with no text of its own is its contents page: its chapters and sub-parts listed under its title as links that Tab reaches and Enter opens, sub-parts with how many sections they hold, and Owen's chapters with the summary he printed at their head. Before, these 35 pages said only "This is a section heading".
- Pressing a row in the Module Manager opens a side sheet with what its publisher says of it: About, Copyright and Source from a CrossWire or Common Weal conf, the eBible catalogue's description, copyright and page, or our own description, credit and licence for the curated packs. The list behind is dimmed, and a click there closes the sheet; below 560sp it takes the whole window.
- Find within general books: Ctrl+F searches the open book, with section results, excerpts, match case and Enter/F3 navigation across sections. The scope switch can limit the search to the current section. Long result lists load in batches without dropping later sections.
- A book's footnote markers open reading-sized note peeks without leaving the page. Common Weal endnotes and older SWORD inline/attribute notes are supported; notes remain available at the end of the section. Search ignores marker labels and finds phrases across them.

### Fixed
- General books remember the visible line within the chapter when reopened, including across a theme change. A removed chapter in a saved position falls back to a real entry, and book updates clear the old table-of-contents cache. Book links and small headings now use the reading paper's contrast colours.
- General-book chapter summaries keep their place above the prose in smaller, left-aligned type, including the already-installed Common Weal Owen editions. Paragraph gaps are half a line, and chapter titles scale with the reading size. New classics builds preserve the source EPUB's summary role.
- Long resource titles no longer push the header and reading page past the window edge. A book's header opens its own table of contents, and scrolling it steps through entries instead of changing the hidden Bible chapter.
- Owen's older CCEL Mortification edition no longer prints “Auto-modernized” editorial notes inside its sentences. Scripture references without a `Bible:` prefix are clickable too.
- Following a Scripture citation with two resources open keeps the source book and opens the Bible in the other pane, including in a narrow window.
- Installed books missing from a stale catalogue remain in the Module Manager. Without a catalogue, their local metadata keeps the Classics grouping, author and Common Weal Press credit.
- The module picker's info page shares the side sheet's layout: the language by name rather than code, the publisher's prose in the reading serif, and no SWORD category name ("Biblical Texts"). A description that repeats the title or About is left out.
- CrossWire's About and Copyright texts showed their RTF codes and HTML links as text ("Henry Beveridge\par Published by"). All 453 catalogue confs now read as plain paragraphs.
- In Books & More, a search hides the curated and Classics shelves and finds a classic once among the results; installed classics no longer repeat in the Installed list.
- The 1689 Baptist Confession's newly visible notes showed escaped dots ("Luke 16,29\.31") in 326 places, and an empty SWORD note before a filled one stayed empty.
- eBible translations described themselves by their language's own name ("Latine"); the description is the title.
- Sizes drop a useless decimal: "290 KB", not "290.0 KB".

## [1.11.0] — 2026-11-11

### Added
- Classics: sixteen Puritan and Reformed books from Common Weal Press (CC0) as general books, one row each in a Classics group under Books & More, hosted on Scriptura's sword-modules source. `tools/build_classics.py` builds them from the press's signed release EPUBs, refuses unsigned books and bad hashes, checks each build word for word against its EPUB, and links about 11,000 Scripture references.
- General books follow `Bible:` links and draw small caps.
- Share as image shows the card as it will be sent, redrawn as paper, shape and the app's name change.

### Changed
- A card too long to set at a readable size is cut at a whole verse and cites only the verses it carries; the sheet says so. Before, the type shrank to 16px and ended in an ellipsis.
- Cards cite in the reader's language, sized and inked to read on a phone. They set the LORD in small caps when the reader does, enlarge the first letter, carry the section heading when headings show, and can carry the Greek or Hebrew of one verse. Cards stay one ink and one gold; red letters stay in the reading view.
- Copy, Export passage and Print set the KJV's marked LORD in capitals when small caps are on.
- Over the Creeds, the Harmony, a devotional or a general book, the header names that page's place, not the last chapter read. A Bible beside it keeps its chapter.
- The Creeds page waits for 1080 px before it opens its side panel and wide rail; its book buttons are 24 px high. A devotional's date bar heads its own page, so both pages of a split start level.

### Fixed
- Print, Export, Bookmark and the writing shortcuts acted on resources with no verses: Ctrl+P on a devotional printed the whole module titled "John 3". They now act only on a Bible or commentary showing on screen, else say why.
- With the focus outside both panes, those shortcuts could act on a pane a narrow window was hiding.
- Share sheets stay bound to the passage they opened on, and cite rendered verses in the translation's own numbering, including split chapters. Disjoint selections, word boundaries, escaped text and underlines survive; copied selections drop footnote markers. Clipboard, rendering and print failures are reported.
- Collecting verses into a sermon or journal kept escaped characters as entities and cited "3, 5" as "3–5".
- The card preview no longer shows a wide card squeezed, and an empty selection no longer opens a card.
- Copying Psalm 119 as an image no longer holds the window for half a second.
- The Creeds strip follows a dragged split or window frame by frame instead of waiting for the drag to stop.

## [1.10.0] — 2026-11-10

### Added
- A third reading of the King James Version, from Deep Dive Bible (CC0), beside the KJV, KJVA and eBible KJV texts. The chapter cache names a file by its path under the reading's base, since this reading's files share a last segment across books. Credited in About.
- The cross-reference bar's caption chooses its set: a short list of the sets this install has, and the pick is remembered. In a narrow window it keeps the set name and drops the verse. With no choice made, the bar shows OpenBible if downloaded, else TSK.
- UBS parallel passages (CC BY-SA 4.0) ship in data/parallels, moved from Hebrew and Greek verse numbers to the KJV's with STEPBible's TVTMS table.
- Thompson's chains on the bar when the TCR module is installed: one chip per chain, its heading and the next verse.
- A Dictionaries set on the bar: the articles in the installed Bible dictionaries that cite the verse, in the reader's languages. A click opens the article above the chip. The index is built in a child process and kept in the cache folder. Easton's bare continuations and repeated keys (Smith's "AB") read right.
- The Tyndale Open Bible Dictionary (6,010 articles) and Tyndale Study Notes (16,923 verse notes, written for the NLT) as modules in Scriptura's sword-modules source (CC BY-SA 4.0). Credited in the README and About.

### Fixed
- A crash in GTK's text layout: Python's cycle collector ran on a search or fetch worker and freed a peek's text view there, while the main loop could still lay it out. The automatic collector is off; the main loop runs Python's own threshold rule once a second.
- Every popover the app had shown stayed in memory (about 15 MB a minute of random use). The arrow guard held its popover; handlers that captured their own tree made cycles the collector cannot break. Closed popovers now release their tree.
- The Flatpak caps glibc at two memory pools: 15 minutes of random use ended at 401 MB, was 494 MB.
- Seven background loads (a general book, a devotional, copy chapter, the startup devotional reference, Compare, the topic chips, Read the difference) had no error path and left the old page or a spinner. A failure now says "Couldn't read {module} — {error}"; in Compare and Read the difference only the Bible that failed says so. The general book's empty message is translated.
- Fourteen idle and timeout callbacks of the shape `lambda: f() or SOURCE_REMOVE` end in their constant now, and a test checks every one in the app.
- A module catalogue member that is a link is no longer written as a link, and a sideloaded module whose name is a path ("../../x") is refused at install.
- The verse-article index keeps 7.4 MB loaded (was 21 MB) and no longer re-reads a stale cache on every verse click.
- Double-clicking "God" in the word peek no longer shows "Children: Adam" from Luke 3:38; the chart is unchanged.
- Thompson's walk no longer stops at a repeated key.

### Changed
- The catena is described as reaching "from the early fathers through the Middle Ages", not "to the Reformers": it holds 35 Reformation quotes out of 87,995.
- CI runs the GTK tests under Broadway (about 640 had skipped), runs pyflakes, type-checks the data layer, and pins Fedora 44. `tools/in-fedora44.sh` runs the same checks on any machine.

## [1.9.2] — 2026-10-31

### Added
- Preferences ▸ Reading Aids ▸ Mark verses the creeds quote: shows or hides the creeds mark beside a verse whose words a creed uses.

### Fixed
- A note, footnote or dictionary peek closes when the text scrolls or the chapter changes. A note peek left open across a chapter change saved its note onto the new chapter's verse.
- Footnote and note peeks widen with the reading size, and a long tags line no longer stretches the note peek.
- A popover's arrow stays on the popover near a screen edge.
- A dictionary peek closed in its first moments, by Escape, a chapter change or a module change, no longer comes back.
- A search for two Strong's numbers joined by OR, such as `strong:H7965 OR strong:G1515`, finds the verses with either word. It found none.
- With Large Text, the Book of Generations, Creeds and Bible Family Tree charts no longer draw labels over each other. Generations grows as a whole, the Creeds threads end on their dots, and the Family Tree's labels fit their places.
- With animations turned off, the Book of Generations shows its charts. Every chart had been drawn 0px tall.
- A click on the hover card lands on the text beneath it instead of doing nothing.
- A word clicked low on the page stays in view when the cross-reference bar and lexicon open below it.
- The other pane no longer scrolls to a clicked verse it already shows.
- The dictionary peek opens about 0.1 s sooner.
- A click that opens a peek no longer brings back the hidden pane header, whose slide moved the peek off its word or closed it.
- No hover card for the word the lexicon below already shows.
- The app no longer spins a processor core at full use after the book picker first opens. The picker's focus callback returned True and ran on every turn of the main loop until the app quit. (Fixed in the updated 1.9.2 build.)

### Changed
- The creeds icon is redrawn: a cross set as a drop cap, followed by lines of text.

## [1.9.1] — 2026-10-31

### Fixed

- **Psalm superscriptions and Psalm 119's letters** were dropped in every
  Bible that has them (KJV, ASV, BSB and LEB lost all 116 superscriptions).
  They are set as Scripture: italic at 92%, on their own line, supplied words
  upright, outside the headings toggle; presentation and passage export carry
  them with their verse.
- **Paragraph breaks** never showed outside poetry. The KJV's ¶ milestone was
  stripped, and a paragraph closed at a verse's end (ASV, BSB, LEB, Platense,
  Vulgate, Synodal, SBLGNT) lost its break. A verse now opens a paragraph
  half a line below the last, the stanza gap; a break inside a verse matches,
  and a hidden heading no longer swallows one.
- **Small-text contrast**: verse numerals, section headings, footnote markers
  and commentary references were fixed colours at 3.1–3.8:1 on the light
  papers. Their colours now come from the paper, at 4.6:1 (7:1 under high
  contrast); numerals are semibold.
- **A cross-reference chip in single-pane view** moved the pane past the
  window's history: no Back entry, and the header kept the old chapter.
- **Back and Forward** returned to the chapter top; they now return to the
  verse the reader was on, in the app's numbering.

### Changed

- The footnote and note peeks take the reading size; cross-reference chips
  keep the interface size up to 12.5pt and grow as its square root above it.

## [1.9.0] — 2026-10-23

### Added

- **The Harmony of the Gospels**, a page that sets the four Gospels side by
  side: A. T. Robertson's harmony (1922, after Broadus), 185 sections in 14
  parts, with the canon tables of Eusebius as a second lens. The accounts are
  read in the Bible beside the page, Matthew to John, and a word whose Greek
  another account also uses is underlined, from the Bible's Strong's numbers.
- A band above the accounts shows where the section falls in each Gospel,
  with threads joining the same event and reaching to similar events. A
  similar event can be set beside the accounts as one more column.
- Links to similar events and to passages said elsewhere, each naming its
  witness; Eusebius's own words under a section only one Gospel tells; short
  fact lines where the text is in question (Mark 16:9–20, John 7:53–8:11),
  with a door to the Greek interlinear's readings.
- **Gospel parallels in the margin**: four dots where a section told in more
  than one Gospel begins; a click shows the other Gospels' passages. Off by
  default; the toggle is in the header's reading tools.
- **Life of Christ in 40 Days**, a reading plan of Robertson's sections in
  order, every account of each, with a door to the day's sections on the
  harmony page.
- Reading plans can read part of a chapter. Opening a plan's reading lights
  the passage and quiets the rest of the chapter; a pill at the foot of the
  page offers the next passage once the end is in view, then marks the day
  read. Every plan has it; the close, Esc or any move of your own ends it.

## [1.8.5] — 2026-10-21

### Added

- **Merriweather** is bundled and available in Appearance ▸ Font, including
  its italic and variable weights.

### Changed

- Parallel presentation shows the Bible abbreviations at the outer corners,
  with the displayed verse reference centered above a divider between the texts.

### Fixed

- Presentation aligns equivalent verses across different Bible numbering
  systems, keeps numbered psalm titles and combined verses, and makes
  Ctrl+L reach the requested text. Each translation keeps its own printed
  verse numbers and references, including across split psalms.
- **UnifrakturMaguntia** now appears in Appearance ▸ Font after an update.
  A font cache saved by the previous release hid it. The corrected 1.8.5 build
  loads bundled font files directly at startup, bypassing cached font folders.
- A settings or reading-position save still in progress at quit can no longer
  overwrite the final save.
- A failed eBible download or removal leaves the translation as it was,
  instead of half-replaced text that the next download would keep.
- Psalm 9 in an eBible translation numbered like the Synodal or the Vulgate
  no longer runs on into Psalm 10, in its text or its footnotes.
- **Match case** searches count only matches in the chosen case toward the
  result limit, so matches in other cases cannot push them out.

## [1.8.4] — 2026-10-12

### Added

- **UnifrakturMaguntia**, a blackletter face, ships with the app and can be
  chosen in Appearance ▸ Font. It covers Latin script only.

### Fixed

- The app no longer closes when the pointer rests in the space below a
  paragraph that hides a footnote marker, a heading, or an embedded widget.
- **Write about today** attaches the readings shown on Today when a plan's
  schedule has lapsed, using the first unread day instead of the last day.
- Concurrent searches share one index builder, including during a module-cache
  reset, so they cannot collide while creating the same temporary database.
- Original-language searches preserve wildcard exclusions such as
  `strong:G26 -lov*`.
- **Match case** checks whole words and adjacent phrases, preserving prefix
  matching, instead of accepting a matching substring inside another word.
- Backup validation rejects malformed completed-day values before restoring
  reading-plan progress.

## [1.8.3] — 2026-09-30

### Added

- **The Creeds.** The Apostles', Nicene, Chalcedonian and Athanasian Creeds,
  each set line by line, with every line drawn to the verses it comes from: the verses whose
  words it uses, the ones that teach what it says, and the Old Testament
  promises it sees fulfilled. Pick a line to follow its threads into the
  Bible, or pick a book to see which lines rest on it. The 1662 English (for
  Chalcedon, Schaff's) sits beside the Greek and Latin originals; disputed lines, and the words the
  Church chose that the Bible does not use, are marked, and explained in the
  words of the Fathers, the confessions and Schaff, each quotation checked
  against its source. 1662 words whose sense has moved ("the quick and the
  dead") are glossed. A verse whose words a creed
  uses carries a small mark in the reading view that opens the creed at that
  line. Open it from the module list.

### Changed

- **Scripture in Stone speaks in its sources' words.** Every artifact now
  quotes the stone itself or an old witness to it where a public-domain text
  exists (Rogers, Breasted, Compston, Deissmann, Josephus, the Bordeaux
  Pilgrim, Pausanias, Pliny), each with its source and checked word for word;
  every verse it bears on is shown with what kind of link it is and its KJV
  text, and contested readings are marked. A link to
  the Apocrypha quotes Article VI and the 1679 Orthodox Creed on what those
  books are. The Bible's mark names its artifact, titles are set in the
  serif, and the search box no longer takes the focus when the page opens.

## [1.8.2] — 2026-09-30

### Added

- **A Spanish and a Russian line under Strong's entries.** Under a Spanish or
  Russian interface, the hover card and the lexicon panel add one line
  under the English entry: how that language's Bible renders the word,
  with the Bible named. "Reina-Valera 1909: amor, caridad" for agape.
- **Bible places in Spanish and Russian.** Under a Spanish or Russian
  interface, the places named in a verse take the names the Reina-Valera 1909
  or the Synodal Bible gives them, and the modern site its local name where
  one is known. Names not yet checked stay in English.
- **Maps in Spanish and Russian.** Under a Spanish or Russian interface, the
  Twelve Tribes and Persian Empire maps show the versions drawn in that
  language, and the Assyrian Empire map in Spanish, each with its own
  credit. They come with an update to the imagery pack, offered in the
  Module Manager.
- **The Bible Family Tree in the Module Manager.** Each English Bible the
  Family Tree knows shows where it sits on the Line, beside its name, and a
  click on that opens its card in the Module Manager itself. "See all on the
  Line" opens the Line showing the Bibles you can install.
- **Begin a lapsed reading plan again from today.** When a plan's days have
  run out with readings left, its menu offers to start again from today. The
  days you have read stay ticked, and today becomes the first unread day.
- **The deuterocanon turns up in search.** Tobit, Sirach, the Maccabees and
  the other books a Bible carries were readable but never found. Search now
  covers them, grouped last in the results.
- **One more tip, shown once:** the footnote and cross-reference switches
  are behind the אΩ mark.

### Fixed

- **A place is named once when it has kept its name.** A place card read
  "Hauran · today Hauran" for 91 places; it now says "Hauran".
- **GOD'S WORD from eBible.org is known to the Bible Family Tree.** Installed
  from there, it had no place on the Line or in Compare.
- **Psalms in the Vulgate and Synodal numbering.** Where these Bibles join
  or divide a psalm differently from the King James, the page now shows the
  psalm named in the header. Psalm 10 no longer repeats Psalm 9, and the end
  of Psalms 116 and 147 can be read and searched at last, under the
  numbering its own Bible prints.

### Changed

- **Wider line spacing again on Scripture in Stone and the genealogy
  pages,** as they had before 1.7.0.
- **Downloads say who is asking.** Every request now names Scriptura and its
  website, where eBible downloads used to claim to be a web browser. Nothing
  about you is sent.

## [1.8.1] — 2026-09-29

### Added

- **Read the difference keeps up with your reading.** Click a verse in the
  Bible beside the Family Tree, or move to one with the keyboard, and Read
  turns to it, even while another view is showing. The header sets it too,
  so with one pane the Family Tree never shows a different place from the
  header. Stepping or typing a reference in Read takes the header and the
  Bible beside it along.

- **A writing page that reads like a page.** In the journal and sermons,
  Markdown symbols fold away once you leave a line and come back on the line
  you are writing, in the margin, so the words never move. Lists show a
  bullet, quotes a bar, and `---` a line.
- **Paragraph styles.** Body, Heading, Subheading and Minor Heading, from a
  menu or Ctrl+0 to Ctrl+3, each shown at its size.
- **A font for your writing.** Newsreader, Noto Serif, EB Garamond, Adwaita
  Sans, Roboto or OpenDyslexic, for every journal and sermon page.
- **Easier reading while you write.** The text keeps the reading page's
  width and line spacing instead of running the full window.
- The formatting buttons light up for what the cursor is in.
- A click on a reference offers to go there; Ctrl+click still goes at once.
- "Saved" shows for a moment after each save.
- **Tables.** A Markdown table in the journal or a sermon lines up in
  columns, with its header in bold over a rule. The pipes fold away off the
  line you are writing. Tab and Shift+Tab move between cells, and Tab in
  the last cell starts a new row.
- **Preach from a sermon.** The new button at the end of a sermon's
  toolbar, or F5, shows the manuscript full-screen on a dark page in large
  type, with the current heading and a timer at the top. Notes in square
  brackets show in gold. The arrow keys scroll and jump between headings,
  and Esc leaves.
- Pasting from a web page or a word processor keeps headings, lists,
  quotes, bold and italic.
- References written `Rom. 10:9`, `Psalm 23`, `Song of Songs 2:1`, `v. 48`
  and `vv. 45-46` now link, and headings of four to six `#` are styled.
- **Read a note where it is.** Click the blue number of a verse with a note
  to read the note and its tags on the page, with Edit note beside them.
- An empty Journal or Sermons page offers New journal entry or New sermon.
- Ctrl+N starts a journal entry or a sermon in the Annotations window, and
  Ctrl+W closes it. The shortcuts window has a Writing section.
- List rows give short dates ("Edited today", "14 Sep"), and a preview no
  longer repeats a heading or runs list items together.
- **Reduce motion is honoured.** With Reduce motion on in GNOME Settings,
  Accessibility, panels, bars and menu pages no longer slide, the listening
  pill fades in without rising, the Family Tree folds and re-arranges in one
  step, the map's "you are here" ring holds still, and a jump to a verse
  lands at once. Fades stay.

### Changed

- The Keyboard Shortcuts window no longer lists scrolling over the chapter
  title with "No Shortcut" beside it. The title's tooltip says it instead.

- The orange mark on a verse you jumped to now fades away instead of
  vanishing, and only the latest verse carries it. The mark on a Scripture in
  Stone plate keeps the same time.
- A jump to a verse more than a screen and a half away lands at once instead
  of racing through the pages between. Nearer jumps still glide.
- Esc no longer closes the Annotations window while you are typing in it;
  it still closes it from the list.
- The note editors on the reading page say Tags, not Topics.
- A verse note is set like the journal: in your writing font, at the
  reading width.
- In a note, Add to "…" sits beside the verse it belongs to.
- A sermon's preaching dates read "Preached 14 Sep", and Series and Part
  are frameless like the title.
- Manage tags has a tag icon of its own.

### Fixed

- Esc now leaves writing mode. It used to do nothing while the mode's
  message showed, then close the whole window.
- Esc over a reference card closed the Annotations window with it.
- A new entry or sermon left without a word stayed in the list as
  "Untitled" until the window was reopened.
- "1 sermon on this chapter" opened an empty Sermons page when the chapter
  was not the sermon's first passage. The journal's door did the same.
- An entry or sermon opened with its whole title selected, so the first key
  replaced it.
- A sermon's Part took letters and then saved no part at all. It takes only
  numbers now.
- Esc did not close the Tag Manager.
- The shortcuts window said "No Shortcut" beside Ctrl + click and
  Ctrl + scroll. It shows the Ctrl key.
- Changing the writing font no longer moves the title, the tools, or the
  page below them.

- A heading exported from the journal came back as literal `####` when the
  file was imported again.
- The word study counted 0 for every word, in the book and in the whole
  Bible, when clicked from an interlinear without the OSHB or MorphGNT
  modules installed. It now counts from the interlinear's own words, and
  says it counts verses.
- Compare opened in the window's top-left corner when the verse it was for
  had scrolled out of sight. It now points from the edge of the page.
- The translation card offered Compare this verse beside an interlinear,
  where it could only say to choose a verse.

- Closing the Today page stretched it into streaks before the reading text
  showed. It now fades, and the header comes back with it without moving
  the page.
- "Continue where you left off" froze for a moment and then opened the
  chapter at verse 1. It keeps your place now.
- Choosing a reading from the Today page froze it before it closed. It now
  waits for the chapter, then fades.
- The Today page opened without the day's verse and prayer, then jumped as
  they arrived. They are there from the start.
- On a wide window the Today page's title opened small, then grew a moment
  later. It opens at its full size.
- Opening Scriptura where you left off showed verse 1, then jumped to your
  place. It shows your place first.
- A `bible:` link opened the last chapter first, then the linked chapter
  from the top, then the verse. It opens at the verse.
- With Evening paper and Night Light on, the paper warmed after the window
  had already appeared.

## [1.8.0] — 2026-09-26

### Added

- **Scriptura has a website**, <https://andresmessina-sdg.github.io/scriptura/>,
  in English, Spanish and Russian: a working reading pane, the install
  steps, and every release's notes. The store listing's homepage, the
  README and the old install page now point to it.
- **Updates find you.** Opening the Module Manager checks for updates by
  itself when its lists are more than a week old, but never on a metered
  connection. A dot on the menu and a count on its Modules row say when a
  text has an update, the module picker says so under its name, and each
  Module Manager tab shows how many of its own are waiting. Each update
  shows its size and what its makers changed, and Update All takes them
  all. On a metered connection, a download over 50 MB asks first. The
  store listing and the website now say that Scriptura goes online to
  check for updates when you open the Module Manager.
- **The Bible Family Tree.** A new entry in each pane's module list, with
  three views: Family, Line and Read.
  The Family shows the Bibles people read today and every Bible they were
  revised from, drawn down the page in time with a note at the moments
  that shaped them (a button puts the notes away for the lines alone). The
  eight Bibles before 1611, back to Wycliffe and Tyndale, fold into one
  line at the top; open it to see them. Hover a Bible to light its whole
  line; arrow keys walk from parent to child. Switch it to By literalness
  and every Bible slides sideways to its place from word for word to free,
  with a key to its marks and ranges, so you can watch a family drift: the
  RSV's line toward word for word in the ESV, the Living Bible's back
  toward translation in the NLT. A List button shows the same family as an
  indented list, and Print makes it a poster for a classroom wall, in
  either arrangement, with a key to its lines and marks.
  The Line lays out every English Bible from word for word to free; find
  one by name, abbreviation or year, and filter by what you have
  installed, by tradition and by era. Compare's See on the Line opens it
  at the Bible you are reading.
  Read the difference shows one verse in every English Bible you have,
  from word for word at the top to free at the bottom, with the Greek or
  Hebrew above and a gloss under each word. Mark differences fades the
  words each Bible shares with its neighbour, so what a translation
  changed stands out. Choose All Bibles and the ones you lack join them in
  their places, each with a link to install it. It opens at the verse you
  are reading, or from Compare's Read the difference; type a reference or
  step verse by verse.
  The Bible you are reading is marked, and pressing any Bible opens its
  card. Under the desktop's high contrast setting the faint lines, ranges
  and dates are drawn darker.
- **About this translation.** For an English Bible, the module list's
  info page now opens a card beside the page: where the Bible sits from
  word for word to free, the line of Bibles it was revised from, the
  Hebrew and Greek texts it translates, notes, and the sources behind
  every fact. Each Bible it names opens its own card. From the card you
  can open the Bible in the pane, install it, compare the verse you are
  on, or show it in the Family.

### Changed

- **Downloads queue up, show their progress, and can be cancelled.**
  Installing no longer waits for whatever else is downloading: each
  download waits its turn and says so on its row, which then shows how
  much has arrived in a ring around the button that cancels it, leaving
  the row's own words whole. Bibles from eBible.org keep
  coming while a pack downloads from elsewhere. Close the Module Manager
  and the downloads carry on; open it again and they are still there.
- **Downloads are checked before they are installed.** A Bible or book
  that comes from the backup mirror, or over CrossWire's unencrypted FTP,
  is checked against the checksum the mirror publishes; an FTP copy that
  fails is swapped for the mirror's, and a mirror copy that fails is
  refused. The curated packs and Scriptura's own Russian and Spanish
  modules are checked against the checksum published beside each. A
  download that fails says it arrived damaged, and nothing is changed. An
  install cut off by a crash no longer leaves its half-unpacked files
  behind in the modules folder.
- **A large pack picks up where it stopped.** A cancelled or cut-off
  download of Bible Imagery or Historical Commentaries offers Resume and
  continues from the last byte. The Module Manager checks for the free
  space first and says how much it needs.
- **Big downloads tell you when they finish.** One over 25 MB that ends
  while you are in another window sends a desktop notification, whether
  it worked or not. Screen readers hear each download finish or fail.
- **Quitting while something downloads asks first.**
- **Compare runs from word for word to free.** Comparing a verse now lists
  your English Bibles from the most literal to the freest, each with a
  small mark showing where it sits. A filled dot means published charts
  place it there; a ring means Scriptura measured it. Hover the mark to
  read which. Compare now shows only the Bibles in the language you are
  reading; the Other languages switch at the top adds the rest, and the
  app remembers your choice.
- **The chapter's first line keeps the rhythm.** The large first letter
  made the gap under the first line about a third wider than every other
  line. That line now steps like the rest, at every line spacing, and the
  letter keeps its size.
- **A break between stanzas is half a line, not a whole one.** In the
  Psalms and other poetry the blank line between stanzas was a full line
  tall, so a break read as a missing line. It is now half as tall.
- **Each search button has one job.** The magnifier in the window bar
  searches the whole Bible, as before, and now says so. The button above
  the page finds words in the chapter you are reading, with its own icon:
  type to highlight, Enter for the next match, Shift+Enter for the one
  before. It used to run a second whole-Bible search when you pressed
  Enter.
- The passage menu above the page now shows three dots across (⋯), so it
  no longer looks like the window's menu (⋮) when the two sit together.
- **A shorter menu, and a Preferences window.** The menu now holds only
  the places you go: Annotations, Modules, Presentation, Appearance and
  your reading plan. Appearance opens beside the page, so you still see
  every change to the text as you make it. The settings you set once are
  in Preferences (Ctrl+,): how the app starts and its language, the
  reading aids, and backing up your study data. Tips, keyboard shortcuts
  and About are under Help, each with its name.

### Fixed

- **The store listing tells the truth about going online.** It said
  Scriptura goes online only to download the texts you choose. Spoken
  readings go online too, so it now says so, and that Preferences can
  turn them off. The website is corrected too.
- The ESV's info page in the module list opened on nothing: a copyright
  sign in its About text stopped the page from being built.
- **A Bible chosen after the Family Tree opened at Genesis 1.** A pane
  showing the Family Tree or a general book kept its own old place while
  the header moved on, so a Bible chosen next opened there, not at the
  chapter the header named. It now opens where the header is.
- **Keys pressed in a dialog reached the page behind it.** Escape with
  Preferences open closed the Today page behind the dialog and left the
  dialog open, and in presentation the arrow keys turned slides. A dialog
  now keeps the keyboard while it is open.
- **Faint stripes showed across the page behind Preferences** on some
  graphics cards, and the menu left a seam under it. The dimming behind a
  dialog no longer lands on a shade the graphics card rounds unevenly, and
  the menu closes as Preferences opens.
- **Moving between the menu's pages left the keyboard nowhere.** Going to
  Appearance, focus now moves to its back arrow, and coming back, to the
  Appearance row, so a keyboard or screen-reader user stays in place.
- **Compare showed the wrong verse beside a Synodal or Vulgate psalm.**
  Those Bibles count a psalm's title as verses, so a verse there has a
  different number in the others: comparing the Synodal's «Помилуй меня,
  Боже» showed the KJV's verse 3, not its verse 1. Compare now matches
  each Bible's own numbering.
- **Compare translations flashed open and closed at once**, from the verse
  menu, the ⋮ button and the Family Card alike. Its Other languages switch
  appeared only after the verses arrived, which resized a popup already on
  screen, and GNOME Shell closed it. The switch is now settled before
  Compare opens.
- **Shortcuts misfired while the Family Tree had the focus.** Ctrl+Shift+C
  did nothing, and Ctrl+P and Ctrl+E printed or exported an empty passage.
  Compare and export now act on the Bible beside the Family Tree, and say
  so when the window is too narrow to show one. Ctrl+P prints the Family
  as a poster, as its own Print button does.
- **Closing the Module Manager mid-download lost track of the download.**
  It carried on unseen, the panes never heard when it landed, and the
  Module Manager opened next offered the same download again; a second
  copy then wrote over the first. Reopened now, it shows the download
  still running, and the panes hear when it lands.
- **Search in an updated module found the old text.** Its search index
  was kept through the update; it is now rebuilt.
- **An update that failed halfway, on a full disk for instance, left a
  broken module.** Modules now arrive whole or not at all, and an update
  no longer keeps files the new version dropped.
- **Updating a locked module lost its unlock key**, and the text came back
  scrambled.
- **An eBible update that downloaded nothing readable emptied the
  Bible.** The copy you have is now kept.
- **Removing a dictionary or general book left its files on disk**, and
  importing one from a file installed it without its text.
- Download errors read as plain sentences in your language, not as
  English error codes.
- Removing a pack while it was updating could be undone by the update.
- On the welcome screen, a Bible installed from the Module Manager did not
  open Scriptura unless it came from CrossWire, and a dictionary alone did.

## [1.7.3] — 2026-09-22

### Changed

- **The interface font now ships with the app.** Scriptura already carried
  its reading faces so the page looks the same on every machine; the face
  the menus and buttons are set in did not travel with them. On a desktop
  that is not GNOME it fell back to whatever the system had, which sets
  lines about a tenth taller. It is bundled now, so the chrome matches the
  page everywhere. Nothing changes for anyone installing the Flatpak.
- **“Evening paper” says when it cannot work.** The switch follows the
  desktop’s Night Light, and not every desktop has one. Where there is
  none the switch is now dimmed and says so, instead of turning on and
  doing nothing.
- The app’s one-line description no longer names a desktop. It says what
  Scriptura does.
- The window bar no longer shows the app’s colour icon on desktops that
  put one there, such as KDE. The window buttons stay where the desktop
  puts them.
- **Double-clicking a word in a Russian Bible finds its article far more
  often.** Russian changes a word’s ending, and the dictionary is filed
  under the base form, so спросил or иисуса found nothing. The
  dictionary now carries Door43’s links from each verse’s words to its
  articles, and a Bible tagged with Strong’s numbers, like the Synodal,
  follows them: a quarter to a third of the words in a book now open
  an article, up from one in ten. The Module Manager offers the updated
  dictionary.
- The starting-library cards on the welcome screen give each download’s
  size in megabytes. “Small download” was on a card that downloads
  about 60 MB.

### Added

- **Search by the Greek or Hebrew word.** A query may now ask about the
  word under the translation: `strong:G26` finds every verse whose Greek
  carries ἀγάπη, `lemma:חֶסֶד` every verse whose Hebrew carries that
  word, and `morph:V-AAM` every aorist imperative. Ordinary words still
  mean what they meant, so `strong:G26 charity` asks the question a
  concordance exists to answer — where one Greek word was rendered that
  way, and `strong:G26 -love` the 26 places it is not — charity, dear,
  beloved. The results are the reader’s own translation, with the count per
  section and per book the search panel already draws. The header names
  the word; where one spelling covers several words, as חֶסֶד covers
  kindness, shame and a man’s name, it says so and offers each. A bare
  `G26` is still a search for that text. Needs the interlinear data,
  which the Module Manager installs.
- **A whole-Bible concordance.** The occurrences list beside a Strong’s
  definition now has a scope: this book, as before, or the whole Bible.
  Long lists page instead of stopping at 200, so a common word can be
  read to its last verse, and Frequency opens the word in search with its
  count per book.

- **The historical commentaries pack has 2,000 more voices on the
  page.** Origen of Alexandria goes from 2,858 comments to 4,271 —
  his homilies on Genesis, Exodus, Leviticus, Joshua, Judges,
  1 Samuel, the Psalms, Isaiah, Luke and the Song of Songs, and the
  commentaries on Matthew, Romans, Ephesians and 1 Corinthians —
  and Ambrosiaster from 1,041 to 1,567. Dionysius bar Salibi joins
  the Syriac voices. A few quotes that showed stray markup read
  cleanly now. The Module Manager offers the new pack.

### Fixed

- A file chooser that cannot open now says so. On a desktop without one,
  Export, Share as image, Backup, Restore and the imports used to do
  nothing at all.
- Where the system cannot play audio, no play button is offered. It used
  to download the reading and then stop without a word.
- The Share and “Written on this chapter” pages of the verse menu fit
  their rows. They opened at the full menu’s height, mostly empty.

## [1.7.2] — 2026-09-17

### Added

- **Textual variants in the Greek interlinear.** A Variants chip beside
  Strong’s, Translit, Gloss and Parsing. With it on, the words the
  Textus Receptus or the Byzantine text add appear in place in ⟦ ⟧ with
  the editions that carry them, a word those editions lack says so
  (− TR Byz), and where they read another word it is named under the
  Nestle-Aland one (Tyn TR Byz: υἱός “son” under θεός at John 1:18).
  Hovering gives the source’s own note. Passage exports name the other
  reading too. The data is Tyndale House’s TAGNT, already on disk; an
  interlinear installed before this release shows an Update button in
  the Module Manager, since the other readings and notes come with the
  new build.
- **Ketiv under Qere in the Hebrew interlinear.** A Ketiv chip beside
  Accents. With it on, a word the scribes corrected shows the form they
  wrote under the form that is read, with its gloss (Joshua 2:13 reads
  “sisters” over a written “sister”). Hovering names both. An interlinear
  installed before this release shows the same Update button.
- **Find and replace in journal entries and sermons.** Ctrl+F, or the
  search button at the head of the page, finds a word without regard to
  case and steps through every use of it; Ctrl+H adds a replace field.
  *Replace All* is a single undo.
- **Ctrl+D bookmarks the chapter you are reading.** Until now the header
  button was the only way.
- **Back and forward from the keyboard and mouse.** Alt+[ and Alt+], or a
  mouse's back and forward buttons, move through the passages you visited.
- **A daily copy of your study data.** Each day the app is first opened, it
  saves your annotations, journal, sermons, bookmarks and plan progress to a
  folder on this device and keeps the last 14 copies. An app left open
  across midnight makes the next day's copy within the hour. *Daily Copies*
  in the menu opens that folder, and *Restore…* starts there.
- **Restore… keeps what it replaces.** Before a restore, a copy of your
  current study data is written beside the daily copies, named
  *before-restore*, so the wrong file chosen is one more Restore… from
  undone.
- **Look up a verse from the GNOME search.** Type a reference such as
  "John 3:16" in Activities to see the verse in the translation you last
  read; Enter opens Scriptura there. A book name alone is not enough, so
  other searches are left alone.

### Changed

- **Single-pane view no longer shows controls for two panes.** The pane
  lock and the swap button are hidden until there is a second pane. A lock
  that is on stays in sight, so a pane that isn't following navigation still
  says so.
- **The annotations list shows the verse, and keeps itself current.** A
  highlight or underline with no note shows a line of its verse, where it
  showed only its colour. A mark made in the reading view appears in an
  open list at once, so the Refresh button is gone.
- **Scripture in Stone and the genealogies say what the evidence carries.**
  A few captions claimed more than is certain: the Pilate Stone as the only
  inscription with his name, a Tiberius denarius as the tribute penny
  itself, the Siloam steps as the ones the blind man stood on. They now
  separate what is certain from what is traditional or debated. What
  Scripture states stays as stated. Spanish and Russian follow.

### Fixed

- **Closing the main window could drop the last sentence of a sermon.** An
  edit still waiting to be saved in the Annotations window was lost when the
  main window closed first. It is written now.
- **Logging out could drop the last sentence too.** The session ending the
  app skipped the close path where the editors write. The app now closes its
  windows first, so what was queued is written and the reading position kept.
- **Restoring study data could keep an old sermon.** If Restore… ran while
  the Annotations window still had an edit waiting to be saved, that edit
  was written over the restored file a moment later: the window showed the
  restored sermon, the file kept the old one, and the next launch showed
  the old one. The waiting edit is now saved first, then replaced with the
  rest.
- **A settings file edited by hand no longer stops the app opening.** A
  paper that was not a colour, a window size below a pixel, a language that
  was not a name, or any setting of the wrong type failed the window while
  it was being built. Such a value now means the default.
- **Russian and Spanish named a mark with a verb.** The annotations list
  and exports labelled an underline «Подчеркнуть» and «Subrayar», which
  read as an order to underline; they now read «Подчёркивание» and
  «Subrayado», and highlights likewise.
- **The back and forward buttons named the wrong keys.** Their tooltips
  said Alt+← and Alt+→, which change chapter.
- **Two copies of the app could erase each other's notes.** Opening
  Scriptura a second time, or clicking a `bible:` link while it was open,
  started a second copy, and whichever saved last wiped out what the other
  had written to your notes, journal and sermons. A second launch now
  brings forward the window already open, and a link opens there.
- **Copying from an eBible translation named its internal id.** A copied
  verse read "John 3:16 (eBible: engwebp)"; it now names the translation,
  as exports have since 1.6.2.
- **With footnotes hidden, underlines and highlights sat one word late.**
  In a chapter with footnotes, an underline on John 3:16 began at "God"
  and ran on under the number 17. Search matches and the flash on a verse
  you jump to were off the same way. They now sit on their words.

## [1.7.1] — 2026-09-15

### Fixed

- **Giving a sermon manuscript a series could close the app.** With a
  manuscript open on the Sermons page, typing a series name or a part and
  then clicking into the text lost the whole window — and, because the
  autosave had already run, it came back with the words but without the
  series. Leaving those two fields re-sorted the list while the click that
  moved the keyboard was still being handled, which pulled the manuscript
  out from under the text you were clicking into. The re-sort now waits
  until the click is finished.
- **Typing in a long manuscript no longer slows down as it grows.** Every
  keystroke re-read the whole text to decide what was bold, quoted or a
  heading — fine for a journal entry, but a sermon of several thousand
  words was spending over half of each frame on it before a single letter
  appeared. Only the lines you are actually editing are re-read now, and
  what is on the page is identical.

### Changed

- **Russian: the verse menu's *Write an entry* is now «Новая запись в
  дневнике».** It had read as an offer to add a bookmark — which is a
  different feature — and the alternatives suggested each named something
  else already in that same menu.

## [1.7.0] — 2026-09-14

### Added

- **The passage actions are no longer behind a right-click only.** Export,
  the verse card, printing and Compare translations lived in the verse menu
  and nowhere else in the app, so a reader who never right-clicked a verse
  could not print a passage at all. The pane toolbar now carries a **⋮** that
  opens that same menu, and **Ctrl+P**, **Ctrl+E** and **Ctrl+Shift+C** print,
  export and compare directly — each acting on your selection, else the verse
  you are on, else the whole chapter. **Shift+F10** opens the verse menu from
  the keyboard, which is the context-menu key on a laptop with no Menu key.

- **The Annotations window now has pages** — *Annotations*, *Journal* and
  *Sermons* — chosen by a switcher at the top of the list, each with its own
  name and glyph. Your marks and your writing are different things to be looking for,
  and the search field, the type filter and the empty state follow whichever
  page you are on.
- **A journal.** An entry is a page where a note is a margin: it has a title,
  a date it is *about* rather than the day it was typed, and none, one or
  several passages. It lives in the list you already have, in canonical
  order — the canon leads here as everywhere else in Scriptura. Entries about no passage at all (a sermon, a conversation, a
  season) are perfectly legal and group at the end, newest first. The type
  filter narrows to entries with a passage or without one, a date-range
  filter finds what you wrote when you can only remember roughly when, and
  tags are one vocabulary across marks and entries together.

  **An entry's passages can be changed after it is written.** Each one is a
  chip you can leave — the name goes to the passage, the ✕ takes it off — and
  *Add passage* takes a reference typed the way you would write it anywhere
  else in the app: *Romans 5*, *Juan 3:16*, *John 3:16-18*. An entry that
  began about nothing can be filed later, which is what a sermon usually
  needs.

  There are four ways in. **Today** offers *Write about today* under the
  day's reading: the entry arrives already anchored to that day's passages
  and quietly records which plan day and which Sunday of the church year it
  came from — provenance you cannot reconstruct later. Right-clicking a verse
  offers *Write an entry* beside *Edit Note & Tags*. **Ctrl+J** opens
  Annotations and **Ctrl+Shift+J** starts an entry on the chapter you are
  reading. Or the pencil in the Annotations header, for writing that is not
  about a passage at all. Nothing is saved until you have written something,
  so starting one and changing your mind leaves no trace.

  An entry is written on a sheet with its tools at the head: **bold**,
  *italic*, heading, quotation and list, with Ctrl+B and Ctrl+I. Every button
  types what you could have typed yourself — a little **Markdown**:
  `**bold**`, `*emphasis*`, `# a heading`, `> a quotation`, and `- a list` —
  so an entry written by hand and one written by button are the same entry.
  The marks you type stay where you typed them — dimmed, so they recede —
  and what they enclose takes the styling as you write. **Enter carries a
  list on**: the next bullet or the next number is already there, an item
  added in the middle renumbers the ones under it, and an empty item ends
  the list. **A reference typed in the body becomes a link**:
  write *John 3:16*, or *Juan 3:16* in Spanish, and clicking it goes there.
  Book names are recognised in the language the app is in, and by their
  standard English abbreviations.

- **Sermons.** A manuscript is a third kind of writing, with a page of its
  own. It has a title, a **big idea** — one line saying what the sermon is
  saying — however many passages it was written against, a **series** with a
  part number, and the days it was **preached**, which may be none: a sermon
  you have not preached yet is simply one the list marks as such, and nothing
  ever asks you for a date. There is no "date written": a sermon is written
  across a span and preached on days of its own.

  The list leads with the series. Each one is a heading, its sermons in the
  order they were preached — part 2 above part 3 even when the passages run
  the other way, which is what a preacher working backwards through a book
  needs. Sermons in no series fall to the end in canonical order. The type
  filter asks the one question a manuscript answers — preached, or not yet —
  the date filter reads the day it was last preached, and the sort offers
  *By series*, *Recently preached* and *Recently edited*.

  The body is the journal's: the same Markdown, the same live formatting, the
  same reference links. **Ctrl+Shift+M** starts a sermon on the chapter you
  are reading, the pencil in the header starts one from nothing, and either
  way it quietly records which Sunday of the church year it was begun for.
  The caption under the sheet says how long it runs — *421 words · ≈ 3 min*,
  at about 130 words a minute read aloud — because a manuscript is written
  against the time it is given.

  **A series can be renamed from its own heading**, which renames every
  sermon in it; type a name already in use and the two series are joined,
  the way the tag manager merges tags.

- **Verses, cross-references, lexicon entries and your own notes can be
  collected into the sermon you are writing.** Right-clicking a verse offers
  *Add to "The Sower Went Forth"* — the manuscript is named, so it can never
  be wrong about where the words went — and drops the verse in as a quotation
  with its reference. A cross-reference adds its reference; a Strong's entry
  adds its headword and gloss; a note you made adds the verse and what you
  wrote under it. Every one of them adds the passage to the sermon's own, so
  a manuscript is never quoting something it is not filed under. The sermon
  collected into is the one you last wrote in, and the row disappears when
  there is no sermon to add to.

- **And the manuscript can ask what you already have.** *From your study*,
  beside the sermon's passages, lists every mark and note you have left on
  them and every journal entry written about them. A note goes in where you
  are writing — the verse, then what you saw in it, then the reference — and
  an entry opens, because an entry is a page and not a quotation. Every other
  door in the app carries writing *into* the manuscript; this is the one that
  fetches.

- **Tags suggest themselves.** Both editors offer the tags you already use —
  marks and entries together, since they share one vocabulary — as you type.
  It is the same list the tag manager cleans up; this is what stops *prayer*,
  *prayers* and *Prayer* being three tags in the first place.

- **The reading page says what you have written about a chapter, and what
  you have preached from it.** Nothing on the verse — the verse number already
  carries the note marker — and rows in the study menu that appear only when
  there is something to say: *3 entries on this chapter* and *1 sermon on this
  chapter*, each of which opens them.

- **Entries can be imported.** *Import entries…* takes Markdown or text
  files, one file per entry: front matter if a file has it, the opening
  heading as the title if not, the file name if not that, and the date from
  the front matter, the file name or the file itself. Nothing is anchored on
  the way in — an entry should not claim a passage its writer did not give
  it — and passages can now be added in a click.

- **Export can take just the entry you are looking at**, and export and
  import share one menu in the header.

- **Numbered lists, and a word count.** The list button numbers from 1 and
  renumbers a range someone else numbered badly. The count sits by the tags
  caption and appears only once there are words.

- **References in an entry now link by their usual abbreviations.** *Jn 3:16*
  in English, *Jn*/*Gn* in Spanish, «Ин. 3:16» in Russian — read from
  SWORD's own per-language abbreviation tables rather than invented here.

- **Search finds your own words.** Searching now answers with **Your notes**,
  **Your journal** and **Your sermons** above the scripture results — your
  marks, entries and manuscripts whose words match, whatever translation you
  are searching. A note leads to its verse; an entry or a sermon opens in
  Annotations. F3 still steps through scripture
  alone.
- **A day you wrote about carries a dot** on the reading plan's calendar.
  It records that something happened, not how well: no count, no chain, no
  streak.
- **The list folds away, and the window can be given over to writing.** The
  button at the head of the editor — or **F9** — hides the list and gives the
  whole window to what you are writing. It works at every width, where the
  back button it replaces appeared only when the window was narrow. **F11**
  goes further and takes everything: the list, the header, the series and
  dates and passages, the formatting row, the tags. What is left is the title
  and the page. Escape, F11, or moving the pointer to the top edge brings the
  window back — the same key and the same way out as reading mode on the
  reading page.

- **Export and print carry the text with them.** The Annotations export is
  now Markdown and includes the verse each mark or entry is about, an SBL
  citation naming the translation, and the attribution line every export in
  Scriptura carries. It writes what the list is showing, so the filters
  choose the scope — one entry, a season, the lot. There is a Print button
  beside it, setting the same serif on the same margins as a printed
  passage. **The open sermon can be exported or printed on its own**, headed
  by its own title rather than by the page it is filed on — the one sheet a
  preacher carries into the pulpit is not the archive it lives in.

- **The Today page opens with Scripture.** It had none on it: the day's
  reading was named and offered, but not a word of it was shown. The first
  verse of the day's first appointed chapter now stands under the reference,
  in the reading voice — the passage, and then a taste of it.

- **The Today page is written on.** Its surface used to be laid paper, the
  wire marks of a paper mould — which is the stock of a *printed* Bible and
  nothing older. It is now prepared skin, with the alphabet written down both
  margins the way a scribe practised it and the way Psalm 119, Lamentations
  and Proverbs 31 are built: the twenty-two Hebrew letters in order, every
  fourth line in Greek, with the older Paleo-Hebrew and Aramaic hands
  surfacing inside it — roughly in the proportion the canon itself is written
  in. The letters run in order, so nothing spells anything. The reading
  column stands on clean skin, as a written block does inside a ruled margin,
  and the whole ground is struck in your own ink, so it follows your paper
  through sepia, the dark papers and the evening blend.

- **At a wide window the date and the day leave the column** and stand in the
  left margin as a Kalendar heading, so a wide screen carries something
  instead of stretching.

### Changed

- **The header steps aside on the Today page.** A header bar wears the
  desktop's colour and the page wears yours, and only one of the seven papers
  ever matched — under a dark desktop a light paper met a near-black bar
  across the top of the page. While the Today page is up the page now runs to
  the top edge and the bar stops painting, leaving only its controls, drawn
  in the page's own ink. The page gets that height back with it, and the
  header no longer repeats a title the page has already given you.

- **Leading is corrected across the app.** Scripture in Stone, the catena,
  the genealogy pages and the projected presentation text were all set looser
  than intended — the projected text at nearly two full lines of space per
  line. They now sit at the spacing they were designed for.

- **The verse menu says which verse it is about, over the middle of it.** The
  reference was a small dim caption pushed against the left edge of the rows
  and read as a row that had lost its icon.

- **A submenu in the verse menu opens at its own height.** *Share* and
  *Written on this chapter* used to open as their two or three rows above a
  few hundred pixels of empty menu, because the page stack kept asking for
  the tallest page's height whichever page was showing.

- **One thing written on a chapter is a row, not a submenu.** If you have
  entries on the chapter but no sermon, or a sermon and no entries, that
  single line now sits in the menu instead of behind *Written on this
  chapter ▸* — the same height, one click fewer. Two of them still earn the
  slide.

- **Writing an entry is a row in the verse menu again, not a slide.** The
  `Write` submenu held a single item until you had saved a sermon, and two
  ever after — a whole extra click for the commonest thing to do with a verse
  after marking it. *Write an entry* sits on the first page, and *Add to
  “…”* joins *Written on this chapter* in the last group, where the rest of
  what you have written already lives.

- **The right-click menu is grouped, and half the height.** It had grown to
  twelve flat rows — 540px for a reader with marks, entries and a sermon
  behind them, against 388px on a fresh install — and five of those rows
  appeared in the middle as your own writing accumulated, so the row you
  reached for moved with use. The three things done oftenest stay where they
  were: the highlight colours — with *Clear* now a fifth chip in the row, the
  same size and shape as the four, instead of a small button stranded at the
  end of it — *Underline*, *Note & Tags* and *Copy verse*. The occasional
  ones are one slide deep behind the verb they belong to — **Write** (an
  entry, or into the sermon you are writing), **Share** (export, as an image,
  print) — with *Compare translations* beside them, and what you have already
  written on the chapter is last, so nothing above it can move. 353px now,
  and the same menu on day one as a year in.

  The pages slide in place behind a back row rather than flying out
  sideways, so the menu never needs room it does not have, and the keyboard
  walks it: arrows move, Right opens a page, Left and Escape come back. A
  screen reader hears menu items in a menu, where before it heard a dozen
  plain buttons in a box. Every row keeps its glyph, and no two rows on a
  page share one — the pencil beside *Note & Tags* and the one beside
  *Write* used to be the same drawing, on the one distinction that most
  needed to be legible.

- **An entry's or a sermon's facts share one line.** The series and its part,
  the days it was preached, the passages it is filed under and the Sunday it
  was begun for each took a row of their own between the title and the first
  line you could write on — more of the window was about the writing than was
  the writing. They sit on one line now, wrapping onto a second only when
  they must, and the sheet gets the room back.

- **The Annotations window folds to one pane sooner** — under 810 pixels
  rather than 660. Between those two widths it kept both panes and squeezed
  them instead, which cut a sermon's quoted verse and its text off mid-word.

- **The Annotations export was plain text and carried no attribution.** It
  listed references and notes with neither the words they were about nor the
  name of the translation they came from — the one thing that must travel
  with a quotation. It is Markdown now, through the same path every other
  export in Scriptura uses.
- **Study-data backup files are now version 3.** They carry your journal and
  your sermons alongside annotations, bookmarks and plan progress. An older
  file still restores, with that section empty — it was written by a
  Scriptura that had none. An older Scriptura will decline a newer file
  rather than restore it and quietly drop what is in it.
- **Notes and tags save themselves.** The Save button is gone from the note
  editor, the chapter-note editor and the Annotations detail pane: what you
  write is written once you pause, when you leave the field, and when you
  close the editor. The highlight and the underline beside them already
  worked this way, so the pane had two save models and now has one. **Escape
  now closes the editor rather than cancelling it** — to take words back, use
  Undo (Ctrl+Z) while the editor is open. A store that cannot be written now
  says so once per run of failures instead of once per write.

### Fixed

- **Resizing the window with the Today page up dragged heavily.** The page's
  ground was redrawn from scratch on every frame the window moved — a
  twenty-step drag struck twenty of them — because it was cached by size and
  every frame of a resize is a new size. The ground now follows the page
  while it moves and is redrawn once it settles.

- **A reading plan could say it was finished while the panel underneath said
  otherwise.** A thirty-day plan begun ten weeks ago reported "Plan complete"
  on the Today page while the plan panel said two of thirty days read. Both
  surfaces had let the calendar decide. Inside the schedule the day is the
  day; once the schedule has run out, the day offered is the earliest one you
  have not read; and a plan is finished only when every day of it is.

- **Opening the menu over the Today page felt stuck.** The page slid away
  while the sidebar slid in, so it was re-laid out at a new width on every
  frame of the other animation — most of a second of dropped frames. Anything
  that opens over the same area now dismisses the page at once instead.

- **A space could open after a quotation mark.** Some translations set the
  opening mark outside the tagged word, which left "say to me: " Flee like a
  bird". French guillemets are untouched — they are set with a space by
  design.

- **A module's centred headings were read as ordinary prose.** Concord
  centres its title page, and both the pattern that draws inline headings and
  the one that detects them matched only a bare `<h1>`–`<h6>` — an `h` tag
  carrying any attribute at all was not recognised. The tag was stripped and
  the text left behind, so "CONCORDIA" and eight more on that one page sat in
  the body copy, and the headings toggle rebuilt nothing because it could see
  no title to rebuild.

- **Double-clicking a word said "No entry" with dictionaries installed.** The
  dictionary peek has been dead since 1.6.2 — every lookup raised inside the
  background task, and a failed lookup is reported as an empty one, so the
  peek looked like a dictionary with nothing to say rather than a broken one.
  The cause was a name: the method that builds the popover calls its box
  `content`, which is also the module the lookup asks for the reading
  language, so the call reached the box. The box is called `body` now, the
  lookup moved out to where nothing can shadow it, and a check across the
  whole repo makes sure no other local is standing in front of a module its
  own scope calls into.

- **A reference typed in an entry could stop linking.** The parser reads
  SWORD's own abbreviation tables, and its recovery path for a locale file it
  cannot decode logged through a name that module does not have — so a handled
  read error became a crash, out through the reference scan and into the timer
  that runs it. Whichever entry was open lost its links, and nothing said why.

- **The search box in Annotations was cut off in Spanish and Russian.**
  «Искать по заметкам, меткам, ссылкам…» and *Buscar en notas, etiquetas y
  referencias…* ran past the end of the field at every width the list can
  take, on all three pages, and the English one on the Sermons page did too.
  All of them fit now, and none of them lost anything they name.

- **The store description still advertised the Study Journal.** 1.6.2 renamed
  it to Annotations and said so in its own release notes, but the feature list
  above them was missed, in English, Spanish and Russian. It now names
  Annotations, and says the thing that actually changed: a mark belongs to the
  verse and appears in every translation.

## [1.6.2] — 2026-09-10

### Changed

- **The Study Journal is now called Annotations.** It lists the marks you
  have made — highlights, underlines, notes, tags — and it was never a
  journal. Nothing about it moved; it goes by its own name.
- **A mark now belongs to the verse, not to the translation you were
  reading.** Highlights, underlines, notes and tags were filed under the
  module they were made in, so a note written in the KJV did not exist in
  the RVR60 and a new translation opened an unmarked Bible. They are filed
  under the reference now and appear in every translation, each one
  numbering them its own way — a Synodal or Vulgate psalter numbers the
  superscription, and its marks stay on the line they were put on. Existing
  marks are migrated on first launch, and the old file is kept beside the
  new one. Two translations marked on the same verse are merged, keeping
  both notes.
- **The Annotations list can be sorted by what you edited last.** The
  module filter is gone — marks are no longer per module — and the sort
  takes its place.

### Added

- **The verse itself, above the note.** The note editor and the Annotations
  detail pane quote the words the note is about. The note editor reads them
  out of the translation you have open; the Annotations window, where a
  mark belongs to no translation in particular, reads them in the one that
  fits the language the app is in — the Berean Standard Bible in English,
  the Nueva Biblia de las Américas in Spanish, the Русский открытый перевод
  in Russian — and falls back to whatever you have open when that one is
  not installed. Long verses are shown four lines deep — the whole verse is
  one hover away, and the note field keeps its room.
- **Marks record when they were made and last changed**, shown on the row
  and in the detail header. Marks made before this have no date and sort
  last.
- **The Old Calendar, which is most of Orthodoxy.** The Orthodox option
  kept the New (Revised Julian) calendar and only that, so a reader whose
  parish keeps the Nativity on 7 January was shown it on 25 December, and
  Theophany on the 6th rather than the 19th. Both calendars are offered
  now. Only the fixed feasts move between them — Pascha is reckoned the
  same way under each, so Holy Week, the Pentecostarion and the Sundays
  after Pentecost were always shared.
- **The Orthodox collects are in Church Slavonic.** Under a Russian
  interface the day's troparion was printed from a 1906 American service
  book, in English, beneath a Russian church line. The tradition now
  carries its own text — Slavonic rather than modern Russian, because that
  is what is sung and what a Russian prayer book prints — with the stress
  marks kept, since it is barely readable aloud without them. Where a
  Slavonic text is missing for a day the English one is still shown, rather
  than nothing. The Nativity of the Theotokos, one of the Twelve Great
  Feasts, had been left out altogether and is now there in both languages.

### Fixed

- **Exporting, printing, sharing or copying from an eBible translation gave
  a blank page.** The World English Bible the English welcome bundle
  installs is one, as are the Nueva Biblia Viva, the Reina Valera 1909 and
  the Biblia en Español Sencillo in the Spanish ones. Export passage, Print,
  Share as image and Copy verse each asked the SWORD library for a chapter
  it does not hold, and it answered with nothing rather than an error, so
  the reference and the attribution line came out with no words between
  them. The Annotations window's quoted verse was blank for the same
  reason. Every one of them now asks whichever source owns the translation.
- **Highlights and notes made in an eBible translation landed on the wrong
  line.** In the Russian Synodal text 1,126 verses were affected, in the
  Clementine Vulgate 1,113 — mostly the Psalms, where a mark on the first
  line of Psalm 3 was filed above the psalm and one on the second line
  painted on the superscription instead.
- **A note could destroy another note in a Vulgate or Synodal psalter.**
  Where those texts print a psalm title as two lines, both are one verse in
  the King James numbering the marks are filed under, so the second note
  written overwrote the first and the second highlight painted on the first
  line. The two lines are told apart now, and a translation that prints
  them as one shows both marks together.
- **“Match case” turned OR searches into AND searches.** Searching
  `Jesus OR Christ` with Match case on returned 258 verses of the 1,217 the
  same search finds with it off — it quietly required *both* words, and
  threw away every verse that carried only one, cased exactly as typed.
  `bread OR wine OR oil` came back with four verses instead of 661.
- **A first run could report that no Bible was downloaded when one was.**
  Three welcome bundles install their Bible as an eBible download, and the
  smallest Spanish bundle carries one specifically so that a bad day at
  CrossWire still leaves the reader with a Spanish Bible. The check that
  asks whether a Bible arrived counted only the other kind, so on exactly
  that bad day it met the reader with “Couldn’t download a Bible” and a
  Back button, with the Nueva Biblia Viva installed and ready behind it.
- **The dictionary opened on the wrong language.** Double-clicking a word
  offers every dictionary you have and opens the one in the language you
  are reading. On a Bible that came from eBible — the World English Bible,
  the Nueva Biblia Viva, the Reina Valera 1909 — it had no language to go
  on and opened them in alphabetical order instead, which in Spanish means
  Easton’s before the Wikcionario.
- **Search could fall back to no Bible at all.** Opening search while a
  devotional is in the pane picks a Bible to search instead; it looked
  only at one kind, so a library whose Bibles all came from eBible left it
  searching the devotional.
- **Exports cited the translation by its internal id.** A worksheet or a
  share card made from an eBible translation was signed `eBible: russyn`
  rather than *Russian Synodal Bible*.
- **A link to a book your Bible has not got did nothing at all.** The
  Scripture in Stone gallery cites 2 Maccabees for the Heliodorus Stele and
  1 Maccabees for the coin of John Hyrcanus; on the 66-book Bible the
  English welcome bundle installs, pressing “Open in the Bible pane” moved
  nothing and said nothing. Cross-reference links, Strong's links, search
  results carried over from another translation and bookmarks all refused
  the same way. Any of them now says which book is missing, in the same
  words the book list uses when it dims one.
- **“Bible in a Year — Blended” promised more than it gives.** It said
  “Four daily readings”, but Psalms and Proverbs are 181 chapters spread
  over 365 days, so that stream is silent on 184 of them and all four speak
  on only 95. The plan is unchanged — no reader's schedule moves — and its
  description now says what it delivers.
- **Two highlight colours wore the same letter in Spanish.** The swatches
  carry a letter as well as a colour, so hue is never the only cue — and it
  was the first letter of the colour's name, which made *Amarillo* and
  *Azul* both **A**. The letters are their own translation now: Spanish
  keeps the English Y G B O, Russian uses Ж З С О.
- **Two eBible psalters were numbered against the wrong text.** The
  Clementine Vulgate and the Russian Synodal text downloaded from eBible
  both merge the Hebrew psalms 9 and 10, so every psalm from there to 147
  sits one number behind — asking for Psalm 23 rendered «Господня земля»,
  which is Psalm 24. Measured against the same two texts as SWORD editions,
  138 of the 150 psalms disagreed; they agree on all 150 now. Three things
  followed from it: the verse grid offered 31 buttons for a chapter holding
  six, the comparison column and the dictionary's verse peek showed a
  psalm's superscription where the other column showed verse 1, and a
  chapter's footnotes could belong to a different chapter than the text
  above them.
- **The devotional could show the wrong day.** Asking a devotional for a
  date was tried in five key shapes and the first answer longer than twenty
  characters was accepted — but a devotional does not refuse a date it has
  not got; it snaps to some other entry and answers with that, at full
  length. The reading shown as today's could be any day of the year. The
  answer's own key is now compared against the date asked for. On a Spanish
  or Russian desktop the app was also asking for «sep 2» and «сен 2», which
  no devotional is written with.
- **Dates read in English whatever language the app was in.** The Today
  page headed a Russian church line with “THURSDAY · 3 SEPTEMBER 2026”.
  Month and weekday names were taken from the system, and a Flatpak carries
  only the languages the desktop itself is set up for — on an English
  machine, only English ones. They come from the app's own catalogue now,
  and the order of the parts moves with them, so a language that writes the
  day first is not made to accept English order to get its own month names.
- **The Russian church line used the civil wording.** It read «Тринадцатое
  воскресенье после Пятидесятницы»; no Orthodox calendar prints that. The
  church counts «Неделя 13-я по Пятидесятнице» — its own word for Sunday,
  its own preposition, and a numeral rather than the spelt-out ordinal. The
  Western traditions keep the civil wording, which is right for them.
- **Slavonic stress marks stood beside their letters in Georgia.** A
  combining accent is drawn over its letter only when the font gives it no
  width of its own. Georgia gives it 13 pixels at reading size, so
  «Све́тлую» came out as “Све ́тлую” — and Georgia is a face the font picker
  offers, so any Orthodox troparion landed in it for the readers who choose
  it.
- **A floating space before a comma, in four places at once.** Verse markup
  is stripped by replacing each tag with a space, which is right between two
  tagged words and wrong in front of punctuation — and the KJV with
  Apocrypha puts its tags between the word and the comma. “For God so loved
  the world , that he gave his only begotten Son ,” is what the Today
  epigraph, the devotional pane, every cross-reference and every dictionary
  gloss were showing. One routine does the stripping now. Thirty-four of the
  eighty-two Anglican collects carried the same space, from the same cause
  in the tool that extracted them; the words are untouched.
- **A highlight stopped at the verse number.** A highlight over a verse
  that begins mid-line covered the number and one space and went no
  further, leaving the rest of the line bare — which at a comfortable
  measure is most verses. The verse number is set smaller and raised, and
  that was enough for the rest of the line to be read as belonging to
  another line.
- **Highlights could load beside the text they belong to.** A freshly drawn
  chapter is still settling for up to a second, and the bands were measured
  from it as it moved, then left where they landed until something else
  asked the page to redraw. Bands are now drawn only once the layout has
  stopped moving.
- **A third corrupt settings file destroyed the second.** A file that
  cannot be read is set aside rather than overwritten, with a timestamp
  added when one is already there — but the timestamp counts whole seconds,
  so the third copy in the same second took the second copy's name. Four
  bad files in a row left two.

## [1.6.1] — 2026-09-02

### Fixed

- **The right-click study menu did not open in the middle of the page.** It
  is placed below the pointer, flipped above when it will not fit there,
  and when neither fits it was not shown at all — so on a window shorter
  than about 1,100px a band across the middle of the column answered
  nothing, while the same verse answered a line higher or lower. The menu
  can now be smaller than it would like: it keeps its full height wherever
  there is room and scrolls where there is not.
- **The Book of Generations opened at its own type size rather than
  yours**, then jumped to yours the moment you changed it. It takes the
  reading size when it is built, as the other document readers do.

## [1.6.0] — 2026-09-02

### Added

- **The Book of Generations.** Scripture keeps lists of names and readers
  skip them, so Scriptura draws them, and binds them as a book: one genealogy
  to a page, turned by the arrows in the running foot, from Adam to Noah
  through to Matthew and Luke laid side by side, with the ten lifespans of
  Genesis 5 on one axis so you can see that Methuselah's years run out in the
  flood year. A table of contents lists the eight pages and marks the one you
  are on, and each page keeps its place, so turning away and back returns you
  to the line you left. The charts are live, not pictures — a folded run of
  ten generations opens in place, a name opens the person, a chip opens the
  verse — and the same
  geometry writes printable plates, so what prints and what is on screen
  cannot disagree. Where a genealogy leaves generations out the gap is drawn
  as a gap, says how many, and cites who does name them. Where Matthew and
  Luke disagree both are shown as their writers give them, with the three
  classical answers set out below and attributed, and none of them chosen.
  Every one of the 165 lines carries the verse it comes from; the build reads
  all 186 citations back against the text and fails if one of them does not
  name the people it is drawn from. In English, Spanish and Russian, with the
  names in each read off the Bibles themselves.

- **Scriptura reads in Russian.** The whole interface — 1,134 strings,
  every one of them, with the three plural forms Russian needs — plus the
  Synodal book names it expects: 1 Kings is 3-я Царств. Names are said the
  way Russian Bible software says them: the references beside a verse are
  «Параллельные места», the interlinear is «Подстрочник», and a module is
  named in its own language to the reader running the app in it. Two fonts
  were set in the wrong voice, because the reading serif carries no Cyrillic
  and nobody had asked it to; the verse card and the printed handout now fall
  through to one that does.
- **A modern Russian Bible, and the first Russian dictionary.** Every
  Russian Bible anyone distributes is the 1876 Synodal or a revision of it,
  and the four Russian lexicons in the SWORD repositories are glossaries of
  the Central Asian translations' own terms — so a Russian reader had
  archaic prose and nothing at all behind the double-click. Scriptura now
  builds two modules and serves them from its own release. The Russian Open
  Bible is a modern text from the Door43 community, complete in 66 books, and
  23 of them — the Gospels, Acts, most of Paul, Genesis and Exodus among them
  — carry a Strong's number, lemma and morphological parse on every word,
  167,212 in all, so word study works in Russian for the first time. The
  Bible dictionary holds 1,018 articles on the terms, names and ideas of
  Scripture. Russian's first run now offers two collections instead of one,
  and the reading window opens on the modern text with the Synodal beside
  it.
- **A Spanish dictionary, where there was none.** Every one of the 168
  dictionaries the SWORD repositories distribute is English, French,
  Russian or Portuguese, so for a reader of the Spanish Bibles the
  double-click this app teaches on first run did nothing. Scriptura now
  builds one and serves it from its own release: a million keys from the
  Spanish Wiktionary, with the 2,691 entries of W. W. Rand's
  *Diccionario de la Santa Biblia* of 1890 laid over them, so *Moisés*
  opens on the prophet rather than on a wicker carrycot and
  *circuncisión* on the covenant rather than the surgery. Looking a word
  up follows Spanish too: the accents the 1909 spellings do not carry
  are ignored, and *alegróse* reaches *alegrar*.
- **First run asks which language you read in, and the answer leads.**
  Spanish used to be a fourth card beside three English ones, which made
  a language a kind of collection rather than the question above them: a
  Spanish reader met four choices of which three were the wrong
  language, with the interface in whatever the desktop had decided. The
  first screen now asks the language and sets both the interface and the
  library offered on the second, where the same three collections are
  filled from what that language actually has — and each card counts its
  own contents, so it can no longer promise a commentary the language
  has none of.

### Changed

- **The language cards say what each language holds**, counted from that
  language's own catalogue and written in that language — "3 Biblias · notas
  · diccionario" under Español whatever language the interface is in. The one
  your desktop already asked for is marked, so the screen shows you its answer
  rather than making you find it.
- **The dictionary peek stopped describing dictionaries and started naming
  yours.** Where a word has no entry it used to say that Bible dictionaries
  index proper nouns and key terms and suggest trying "covenant" or
  "atonement" — advice written when the only dictionaries were English Bible
  dictionaries, and false for the Spanish reader whose dictionary answers
  ordinary vocabulary. It now says which dictionaries were searched.
- **Scripture in Stone opens as soon as you ask for it.** The gallery
  decoded all 56 of its photographs before it would appear — 485ms of
  waiting, and 126MB of texture held for as long as it stayed open, to
  show you the two plates that fit on screen. The pictures now load as
  they come into view and are dropped once they are well past it: 102ms
  to open, 31MB held, and nothing moves under you as they arrive.

### Fixed

- **Jumping to a reference took English book names only.** Typing
  «Бытие 3» — the name the book picker two inches away was showing —
  flashed the box red, and had done the same to *Génesis 3* since Spanish
  shipped. The jump bar now takes the name you are reading as well as the
  canonical one, including the part of it you would actually type: Russian
  calls the Gospel «От Иоанна» and a reader types «Иоанна».
- **Book names sat in English inside a translated interface.** The
  cross-reference chips under a verse, and the per-book bars inside a
  search result's chart, were built where the English name is the key and
  never translated on the way out — so «Большие пророки» opened onto
  "Isaiah / Jeremiah / Ezekiel" with «Исаия 1:2» in the results beneath.
- **Scripture in Stone was English in every language.** The gallery is
  curated in TOML, which the string extractor cannot read, so none of its
  342 strings had ever reached a catalogue: a Russian reader opened
  «Писание в камне» onto a page headed "Scripture in Stone" and read 62
  captions, 11 introductions and a 15-entry glossary in a language they
  had not chosen. They are translated now at the one place every display
  site reads from, which covers the page, the artifact dialog and the
  search index together. Three things stay as printed, because a
  photographer's credit, a library catalogue and a verse chip each need
  the words they were given. Two Spanish cards also quoted a Bible no
  Spanish collection installs — every Spanish Bible here has «¡Grande es
  Diana de los efesios!» where the cards said «Artemisa», so the chip
  beside the sentence opened a verse naming someone else.
- **Translated labels overflowed the places that hold them.** A paper
  chip draws its name inside a fixed 56px ring, so «Грифельный» ran
  through it and lost its Г — and the Spanish *Personalizado* had been
  spilling since Spanish shipped. The Module Manager's four tabs share
  one header, and both translations were cut mid-word in the one place
  you are choosing between four of them. The names are shorter now, and
  two tests measure every one of them in every catalogue, in pixels.
- **The menu's cards lost their right-hand corners.** The panel reserves a
  gutter for its scrollbar, and the content underneath it had a minimum
  width equal to the whole panel — one long font name in the appearance
  card was setting it — so the overflow came off the right edge in every
  language. Opening Advanced made the whole panel jump wider, too.
- **A first-run download that failed for a module that exists.** The
  list of available modules is cached and nothing aged it out, so a
  profile that had read the list before a module was published had no
  row for it; the install fell back to a repository that module had
  never been in, and the download 404'd. Every profile that had ever
  opened the Module Manager was in that state when the Spanish
  dictionary shipped — the collection installed, reported a warning, and
  opened a reading window with nothing behind the double-click the same
  screen had just taught. The list is refetched now whenever it has no
  row for something the collection asks for.
- **Closing the first-run window mid-download left part of a library.**
  The install runs in the background and the titlebar close button stayed
  live through all of it, so closing at the fourth module of eight ended
  the app with some of the collection on disk, no record of what to open
  on, and nothing said about either. It asks now: whatever has arrived is
  kept, and it says where the rest can be downloaded later.
- **Russian was set in whichever serif the machine happened to own.** The
  app's reading serif carries no Cyrillic, so every Russian word fell out
  of the chain to a face nobody chose: Georgia on one machine, DejaVu
  Serif on the next. The widest of them was struck through by the
  genealogy charts' own column rails, which broke around a name by the
  size of the type rather than the size of the ink. Russian now sets in a
  serif the app ships with, the same one everywhere, and a rail breaks
  around what is actually on the paper.

### Internal

- Flatpak packaging: the catalogues ship with the app rather than in a
  locale extension that arrives empty on a host set to another language,
  and the icon is one flatpak will export past a validator that can read
  SVG.

## [1.5.0] — 2026-08-19

Scriptura in Spanish, and the books it would not open.

### Added

- **Scriptura speaks Spanish.** The whole application — menus, dialogs,
  the Module Manager, first run, the reading plans, the liturgical
  calendar and all 66 book names. A picker sits in the header of the
  first screen you meet and in the menu thereafter, each language listed
  in its own name.
- **Spanish Bibles, and a Spanish reading.** La Biblia de las Américas
  and the Nueva Biblia de las Américas (Lockman), the Versión Biblia
  Libre, and Straubinger's, whose 13,099 footnotes are paragraph-length
  commentary. La Biblia en Español Sencillo brings text and narration
  from one publisher, all 1,189 chapters.
- **The deuterocanonical books.** A translation that carries them shows
  them in an appendix after Revelation. They were unreachable before:
  the navigation stopped at 66 books, and asking a versification for a
  book it has never heard of clamps to its last one, so Tobit read back
  Revelation without anything looking wrong.
- **Every dictionary you install now appears**, whatever language it is
  in. The list had been filtered to English, which hid a dictionary the
  reader had gone to the Module Manager and installed on purpose.
- **The app draws its own icons.** The toolbar is the same line art on
  every desktop instead of whatever the local icon theme supplies — a
  KDE reader was meeting colour cartoons. The window controls are still
  the desktop's own.
- **Nineteenth-century plates** join the imagery pack, and an installed
  pack that has fallen behind the published one now offers its update.
- **Letter spacing.** Appearance → Advanced now opens the space between
  letters, from the face's own metrics up to a fifth of the type size.
  Widening it is the best-supported thing typography can do for a reader
  who finds text hard going — better than any special typeface — and it
  is set as a proportion of the size, so it holds when you change how
  big the text is.
- **OpenDyslexic is bundled.** The typeface now sits at the top of
  Appearance → Font, so a reader who wants it does not have to go and
  install one. It is offered honestly: testing has found no gain in
  reading speed, and the app says so where you choose it — but readers
  who find it easier find it easier all the same. It reads noticeably
  wider than the serif, so expect a longer chapter.
- **Scriptura follows the desktop's high-contrast setting.** Turn on
  *Accessibility → Seeing → High Contrast* and the app's own outlines
  come with it: the chips, swatches, cards, buttons and panel edges it
  draws are all lifted over the 3:1 contrast the guidelines ask of a
  control's boundary, in both light and dark. Nothing moves and nothing
  changes size — only how clearly each edge is drawn.
- **Readings on the desktop's media controls.** Whatever the app is
  reading aloud — a chapter, a psalm, either devotional — now appears on
  the media keys, the lock screen and the Shell's media control, named by
  what it is: "John 3", from the Berean Standard Bible. Play, pause, stop,
  skip back, reading speed and volume all work from there. There is no
  next or previous, because a reading stops at the end of its chapter and
  does not read on.
- **Quiet the rest of the page.** An optional reading focus: the passage
  you are in stays on lit paper while the rest of the page is laid back
  under a veil of that same paper — its heading stays with it, and
  nothing moves. It follows your scrolling, not your cursor, and it
  needs a translation that marks its own section headings. Appearance →
  Advanced → *Quiet the rest of the page*, off until you ask for it.
- **First run opens on a Bible and a commentary** rather than the same
  text twice, installs the collection you choose for real, and hands you
  the gestures reference where the gestures are taught.

### Fixed

- **Strong's numbers were invisible in the Spanish texts that carry
  them.** SpaRV1909 writes `Strong:` and both copies of the renderer
  read `strong:`, so a fully tagged Bible showed none of its 31 tagged
  verses in Genesis 1 — while search, which ignored case all along,
  found what the page refused to mark.
- **Texts imported from eBible keep their Strong's numbers** instead of
  discarding them at import, and an eBible translation that has fallen
  behind its source now offers an Update — the button used to be there
  whether or not there was anything to update.
- **The page holds still.** Flipping the theme, showing footnote
  markers, switching to old-style figures and lighting the drop cap
  recolour the chapter instead of rebuilding it; where a rebuild remains,
  your reading place is held through it, including in poetry, where the
  probe used to land between lines and lose the position.
- **A settings file the app cannot read is set aside, not overwritten.**
  A backup that did not reach the disk now says so, and a module archive
  that tries to write through a symlink is refused.
- **The lexicon hint no longer fires where tapping a word does nothing** —
  it is now gated on the text actually carrying Strong's numbers.
- **A long footnote now opens.** Where a note runs to an essay rather
  than a line — Straubinger's Spanish Bible writes 2,400 characters of
  commentary on one verse of Psalm 51 — the note asked for a popover
  taller than the window, which GTK will not place, so the marker did
  nothing when clicked while a shorter note two lines below opened first
  time. The note now opens on whichever side of the marker has more room,
  and scrolls inside the peek when it is long. The lexicon's verse peek
  and the Strong's hovercard are held to the same rule, so a long verse
  or a wordy gloss can no longer be unopenable either.
- **Voices of the Church: numbers were losing their thousands.** Four
  quotes printed figures like "Hezekiah routed 185, of the enemy" — a
  parser upstream had been dropping the digits after the comma. Fixed at
  the source and carried in the rebuilt pack, along with Origen on
  Romans and Jeremiah (+914 quotes), two verses reattributed from Jerome
  to Pseudo-Jerome, and a commentary wrongly given to Pacian of
  Barcelona removed. Installed packs will offer the update.

## [1.4.0] — 2026-07-27

Chapters read aloud, and passages you can take with you.

### Added

- **Chapters read aloud.** With the Berean Standard Bible open, the
  headphones in the pane toolbar bring up a small player over the page —
  the whole canon, all 1189 chapters, narrated by Bob Souer and dedicated
  to the public domain by the translation's own publisher. It carries
  play, back fifteen seconds, how far through you are, how long the
  chapter runs, and a reading speed from 0.75× to 2× that holds the
  narrator's pitch — set it once and every chapter follows. The player is
  drawn from your own paper and ink, so it belongs to the page rather
  than sitting on it. Chapters are fetched one at a time as you press
  play and kept for later, so a chapter you have heard stays available
  offline; a fetch that fails now says so instead of quietly stopping.
  Turn it all off under Appearance → Advanced → *Spoken readings*.
- **Spoken devotionals** from their publishers' own feeds — Spurgeon's
  Morning and Evening, the Psalms read one at a time, and the day's
  Daily Strength reading on the Today page.
- **Take a passage with you.** Export it as a study worksheet in Markdown
  or plain text, carrying your own notes and highlights, with optional
  interlinear, textual-variant and church-fathers layers. Citations
  follow the SBTS/Turabian short form.
- **A verse as an image**, set in the app's own serif on its own paper —
  three shapes, saved to a file or copied straight to the clipboard.
- **Print a passage** as a study handout, paginated so no line is ever
  cut in half.
- **The section headings your translation ships.** Until now they were
  dropped altogether. Move a whole thought at a time with `[` and `]`,
  and see at a glance which sense-unit you are reading.
- **The reading pane from the keyboard, throughout.** Step between verses
  and words with the arrow keys, open the lexicon, a footnote or the
  dictionary with Enter, and hear every move announced by a screen
  reader.
- **More of the Roman calendar's collects**, and a steadier Today page.

### Fixed

- **Modules keep installing when CrossWire's server is down.** The app
  falls back to FTP, and then to a mirror of everything CrossWire's own
  licences allow anyone to redistribute.
- Every translation now gets its verse-one drop cap, and commentaries
  render the inline titles they carry.

## [1.3.0] — 2026-07-10

The original languages, word by word.

### Added

- **Two interlinear reading surfaces** — the Greek New Testament and the
  Hebrew Old Testament (Tyndale House data). Every word carries its
  English gloss and parsing, with transliteration and Strong's numbers a
  chip away and the lexicon a click away. A Hebrew Accents chip calms the
  cantillation marks.
- **A Scholar's Greek Lexicon pack.** Abbott-Smith becomes the brief
  Greek entry, with the full Liddell-Scott-Jones one click deeper.
  Scripture citations inside entries are live — click one to peek the
  verse in place, or send it to the other pane.
- **Presentation mode.** Press F5 to project the current passage
  full-screen for a projector or mirrored display, with paging through
  chapters, a verse-per-page toggle, live type-size control, and a
  side-by-side parallel view of two translations.
- **Passage chips on the maps.** A map in Scripture in Art carries its
  passage as a chip — click it to drive the partnered Bible pane there.
  The Historical Commentaries pane shows place chips for the verse under
  commentary: click one for the place's photo and identification, without
  displacing what you're reading.

### Fixed

- Greek in the reading panes now renders with correctly composed accents
  on systems where the default serif drew them detached.

## [1.2.0] — 2026-07-05

Getting started, made discoverable.

### Added

- **Tips & Gestures.** A guide in the menu gathering every reading
  gesture in one place.
- **Gentle one-time tips** point out a hidden gesture — tapping a verse
  for its cross-references — the first time it is useful, then never
  again. You can turn them off at any time.

## [1.1.0] — 2026-06-28

Customizable reading appearance.

### Added

- **A reading appearance you choose.** A new Appearance panel: pick the
  paper — Paper, White, Sepia, Green, or a colour of your own — with ink
  that adapts to the page, a warm one on sepia and so on.
- **Reading plans redesigned** around a Today view and a month calendar
  of your progress.
- **Historical Commentaries.** An optional church-history commentary
  pane: how the church read each verse across time — the ante-Nicene
  fathers, the medieval doctors, and the Reformers — as chronological
  cards grouped by era, synced to the verse you're studying. Download
  the pack from Module Manager → Open Databases (compiled from the
  public-domain HistoricalChristianFaith Commentaries Database).
- **Import your own SWORD modules.** A `.zip` you already have on disk
  (a commercial translation, a shared draft, anything CrossWire doesn't
  carry) installs via Module Manager — an import button plus drag-and-
  drop, with a preview sheet and support for cipher-locked modules.
- **Remove a module from the pane picker.** The picker's info page now
  has a "Remove module" action, behind a confirmation.
- **Manage search history.** Each recent search has a remove button, a
  "Clear" button wipes the list, and searching an empty field returns
  to the recent-searches view.
- **Guided first run.** The welcome screen now offers three curated
  starting points — *Just reading*, *Reading + study* (recommended), and
  *Full library* — framed by what you get rather than by SWORD module
  names, so a newcomer can pick one and start reading. Everything stays
  addable or removable later from the Module Manager.

### Fixed

- Faint text trails when scrolling the reading view under Flatpak.
- Wrong/missing cipher key on an encrypted module now shows a "the
  cipher key may be incorrect" message with an Edit Key action instead
  of rendering gibberish (or nothing).
- Global keyboard shortcuts now work reliably from launch and after the
  window loses and regains focus. They were dispatched through a
  focus-dependent key handler that went dead whenever no widget held
  focus on Wayland; they're now window actions with accelerators.
- The chapter-note editor now opens as a dialog instead of a popover, so
  its text field reliably accepts keyboard input on Wayland.
- Verse highlights (and the search-match and navigation-flash highlights)
  now render as uniform bands that hug the text — no more tall blocks on
  the drop-cap line, notches around verse numbers, or per-verse stepping
  — and stay aligned at any font size, line spacing, or margin.

### Changed

- Bold and justified move to compact controls beside the font, and the
  menu's sections gain a clearer, calmer layout.
- **Empty placeholders are now actionable.** The “can’t read this module
  here” and “passage isn’t in this module” pages offer a *Choose another
  module* button (it opens the module picker), and a locked module offers
  *Edit Key* — instead of only describing what to do.
- **UI polish pass.** Consistent transition timing across panels and menus,
  search-result bars that follow your GNOME accent colour, and the lexicon
  toggle regrouped with the reading-view controls rather than the
  navigation buttons.

### Internal

- **Shared empty-state widget** (`empty_state.py`) deduplicates the compact
  placeholder used by the search panel and study journal; `style.css` now
  documents the spacing / radius / motion scale as a convention.

- **`content.py` routing facade** over the SWORD / eBible / catena
  bridges, so source dispatch lives in one place rather than scattered
  `if/elif` chains.
- **`ModulePicker` extracted** from `pane.py` into `module_picker.py`
  (the module selector popover); plus a consolidated module-flag helper.
  From a whole-app code review.
- **Keyboard shortcuts as GActions.** Global shortcuts moved to window
  actions + `set_accels_for_action`; the Keyboard Shortcuts window is now
  an `Adw.Dialog` with `Gtk.ShortcutLabel` key-caps read back from the
  action map. Only Escape and Home/End remain on a key controller.
- **Modern dialog / widget pass.** Note editors and the module-import
  sheet converted from transient `Adw.Window` to `Adw.Dialog` (dropping
  their manual Escape handlers); journal export uses `Gtk.FileDialog`;
  the catena and "can't read this module" placeholders use
  `Adw.StatusPage`.
- **Highlights painted, not tag backgrounds.** `BibleTextView` draws the
  verse / search / flash highlights as uniform bands in `do_snapshot` (from
  zero-visual marker tags `hl_bg_<hex>` / `_search_hl` / `_flash`); GTK tag
  backgrounds hug line metrics and broke on the drop cap and small verse
  numbers. Anchored to the display-line start so adjacent bands can't drift.

## [1.0.1] — 2026-05-28

Packaging fixes.

### Changed

- The build moved to meson, for a cleaner Flatpak install.

### Fixed

- SWORD's CMake now links libcurl properly (upstream bug API-263). It
  had been substituting a deprecated singular variable that modern CMake
  no longer sets, so the link silently pulled in nothing.

### Internal (post-1.0 cleanup)

- **Logging migration.** Replaced ~25 `print('[tag] …')` sites across
  11 modules with the standard `logging` module, rooted at the
  `scriptura.*` logger tree. Exception handlers now use
  `_log.exception()` so caught errors include a traceback —
  invaluable for debugging user-reported SWORD setup issues.
  Verbosity is controlled with `SCRIPTURA_LOG_LEVEL` (default
  `WARNING`); README's "Reporting bugs" section asks users to attach
  the `DEBUG` output to issues.
- **`Adw.MessageDialog` → `Adw.AlertDialog`** in `study_journal.py`
  (rename / delete tag, export error). `MessageDialog` is deprecated
  in libadwaita 1.6 and emits runtime warnings.
- **Tests for the pure-Python bridges.** 91 new tests across
  `paths.py` (XDG resolution + legacy migration), `bookmarks.py`,
  `settings.py` (debounce + corrupt-file recovery), and
  `ebible_bridge.py` (USFM parsing + SQLite-backed verse storage).
  Total suite: 227 tests.
- **Type hints — persistence layer.** Annotated `paths`, `bookmarks`,
  `settings`, `annotations`, `module_positions`, `reading_plans` with
  modern syntax (PEP 585/604). Introduced TypedDicts for the
  on-disk shapes (`Bookmark`, `Plan`, `ChapterNoteData`). `mypy.ini`
  enforces `disallow_untyped_defs` on these six modules and runs
  clean (the rest of the tree remains `ignore_errors` for now,
  widening module-by-module). Tooling: `mypy>=1.10` added to
  `requirements-dev.txt`.
- **CSS centralised.** All static styling moved from five inline blocks
  (in `search_panel.py`, `annotation_dialogs.py`, `study_journal.py`,
  `window.py`) into `data/style.css`. A small `styles.py` loader calls
  `Gtk.CssProvider.load_from_path` once at startup. The per-pane dynamic
  CSS (font family, size, line spacing, user-chosen text color) stays
  in `pane.py` since it depends on runtime state. Saved ~160 lines of
  per-module CSS plumbing; one place to edit, with editor syntax
  highlighting and a clearer comment trail about Revealer-shadow and
  `@view_bg_color`-vs-`@card_bg_color` quirks. Flatpak manifest updated
  to install `data/style.css` and the previously-missing
  `genbook_reader.py` and `styles.py`.
- **Generic Books subsystem extracted from `pane.py`.** ~270 lines
  of TreeKey rendering, prev/next/TOC widgets, async fetch, and
  entry-path persistence moved into a new `GenbookReader` class in
  `genbook_reader.py`. `pane.py` drops from 2 681 → 2 381 lines;
  the new file is fully type-hinted and joins the strict mypy
  surface. Behavior is unchanged — same icons, same fallback
  heuristics, same TreeKey auto-scroll. The pane retains
  `_is_genbook` because it gates pane-level chrome and dispatches
  between verse-keyed / genbook / devotional render paths.

## [1.0.0] — 2026-05-23

First Flathub release. The app gets its proper name, a hardened
persistence layer, and the Flatpak packaging story closed.

### Name

- **Renamed from Bible Reader to Scriptura.** Latin for
  *Scripture* — distinctive, memorable, and aligned with the
  audience this app is built for. App-ID is now
  `page.codeberg.andresmessina.Scriptura`.

### New features

- **Pane-swap button** in the headerbar (alongside the single /
  split toggle) — flips the two panes' modules in one click,
  preserving scroll position via the new per-module memory.
- **`bible:` URI scheme** — `xdg-open 'bible:John+3:16'` opens
  Scriptura at the requested reference. Works for both `+`-
  encoded spaces and proper `%20`. Lets external apps
  (browsers, chat clients, notes) link directly into Scripture.
- **Current-verse indicator** — the active verse number wears a
  subtle accent (purple, bold). Persists across annotation saves;
  cleared on chapter change. Distinct from the click-flash and
  from annotation highlights.

### Persistence

- **Per-module position memory.** A single record per module
  tracks the last reading position (top verse for verse-keyed
  modules, entry path for Generic Books). Both panes consult the
  same store, so swapping modules between panes — or opening the
  same module in either pane on next launch — returns to the
  last place it was viewed.
- **Atomic writes** across every state file (annotations,
  bookmarks, settings, module positions). A crash mid-write
  leaves the original file intact instead of truncating it — your
  annotations are no longer at risk if the system loses power
  during a save.
- **Debounced + locked-down module-position writes.** A pane
  swap fires two module changes in quick succession; the
  debounce coalesces them into one disk write, and the lock is
  released before disk I/O so concurrent callers don't serialise.

### Performance

- **LRU caps on chapter and Strong's caches.** Reading the entire
  canon in one session previously grew memory by ~230 MB. The
  cap holds steady-state at ~175 MB. Re-rendering an evicted
  chapter costs one SWORD round-trip (~20–80 ms).
- **Lazy Whoosh import** — `sword_bridge` no longer pulls in the
  full-text search engine at startup. Cold-start of the bridge
  module dropped from ~102 ms to ~90 ms. Whoosh loads on first
  search.
- **Cheap module-presence probe.** The welcome-vs-main decision
  reads `~/.sword/mods.d/` directly instead of instantiating
  `Sword.SWMgr()` (105 ms → 0.09 ms). The full SWMgr init still
  happens — just after first paint instead of before it.
- **Stop caching Strong's misses.** A failed lookup is no longer
  permanently cached as `None`; subsequent clicks on the same
  Strong's number will retry, so installing the missing module
  takes effect immediately.

### Stability fixes

- **Pane-swap scroll preservation** for all common chapter
  positions, not just deep scrolls.
- **`bible:` URI** parses from `sys.argv` directly — Gio.File
  doesn't always round-trip custom URI schemes cleanly.
- **Welcome / panel UI:** shadows on overlay panels (menu,
  search, F11 exit button) no longer render with 90° artifacts
  on certain themes. Borders carry the visual weight; revealer
  clipping no longer fights the shadow.
- **Genbook position saved as a string,** not a list of
  characters. (A regression introduced during the per-module
  refactor that broke Concord / Westminster Confession startup
  briefly during testing.)

### Code health

- **Extract pane search into its own module** (`pane_search.py`,
  ~345 lines). `pane.py` shrank from 2 831 to 2 607 lines as a
  result; the external interface for window callers stayed
  identical via property delegators.
- **PROJECT.md → ARCHITECTURE.md.** The project brief is now a
  neutral architecture document; AI-assistance acknowledgement
  is consolidated into a single paragraph in the README.

### Packaging

- **Flatpak builds and runs end-to-end** in clean Zorin OS 18
  VM and on Fedora. The SWORD-Python binding integration is
  solved via `greg-hellings/python-libsword` 1.9.0.post1, which
  ships pre-generated SWIG output and links against the
  libsword built in the same manifest.
- **Bytecode precompiled at install** (`python3 -m compileall`)
  so first launch doesn't pay the compile cost.
- **Atomic-write tmp files** auto-clean — the rename pattern
  overwrites the same `.tmp` path on each save, so no orphan
  files accumulate.

### Tests

- 124 → 136 tests, all passing in under a second. The 12 new
  cases cover `module_positions` round-trip, kind discrimination,
  chapter/book scoping, legacy data recovery, debounce, and
  flush behaviour.

## [0.9.0] — 2026-05-21

First public testing release. Everything below is stable and
exercised in real reading sessions; the only thing standing between
this and a 1.0 tag is the Flathub submission round-trip.

### Reader

- Two-pane reading view with per-pane sync locks and an independent
  module selector on each pane.
- SWORD module support: Bibles, commentaries, devotionals, and
  Generic Books (tree-keyed reference works).
- eBible.org modern translations (LEB, BSB, etc.) via a SQLite
  backend, surfaced as just-another module in the picker.
- Greek and Hebrew Strong's lexicon with hover-only word underlines,
  a per-pane lexicon panel, word-study list across the current
  book, and Greek (Robinson via MorphGNT) + Hebrew (OSHB)
  morphology displayed in the header.
- Adjustable reading-column width via Text Appearance slider
  (540–1600 px); scrollbar sits at the pane's outer edge for a
  modern reader feel.
- F11 reading mode with a hover-to-reveal exit affordance at the
  top of the window for users who don't remember Esc/F11.

### Annotations

- Four highlight colors plus underlines plus per-verse and
  per-chapter notes with topical tags.
- All annotation actions are in-place tag mutations — the scroll
  position never moves on save.
- Soft pastel highlight palette at render time; underlying storage
  values unchanged for forward compatibility.
- Drag-select across verses works; Ctrl+C copies with the verse
  reference prepended.

### Cross-references and topics

- Slim single-row cross-reference bar at the bottom of the window.
- OpenBible.info's 340 000-reference database (CC-BY), with TSK as
  the fallback.
- OpenBible topical tags surfaced as Suggested chips inside the
  note editor.

### Search

- Whoosh full-text per-module search with a canon-distribution
  bar chart and click-to-navigate results.
- F3 / Shift+F3 step through results without re-opening the
  panel; tolerates a closed panel by re-revealing.
- Aa match-case toggle (Whoosh post-filter for SWORD modules;
  SQLite GLOB for eBible).
- Matched-word highlighting in the chapter on arrival from a
  search result (5-second amber highlight, distinct from the
  yellow verse flash).

### Study Journal

- Master-detail layout: sidebar with type / tag / module / book
  filters + free-text search; detail editor on the right with
  color swatches, underline toggle, tags entry, and a note
  TextView.
- Live-save for color and underline; explicit Save for note +
  tags so unsaved text isn't blown away by a swatch click.
- Clickable tag chips on rows filter by that tag.
- Tag Manager dialog (rename / merge / delete) launched from a
  header button.

### Reading plans

- Six built-in plans: Bible in a Year, Blended (4-stream
  OT+NT+Psalms+Proverbs), OT in a Year, NT in 90 Days, Psalms in
  30 Days, Proverbs in 31 Days.
- Day-by-day progress tracking with a today highlight; multi-passage
  days surface a small popover.

### Devotionals

- Spurgeon's Morning and Evening (SME) with morning/evening
  section split; other devotionals supported through the standard
  Daily Devotional SWORD convention.

### Generic Books

- Tree-keyed reference works (Didache, Westminster Confession,
  Book of Concord, Dark Night of the Soul, Apostolic Fathers)
  read via a TOC popover and prev/next entry buttons.
- Breadcrumb title above the entry body for deep hierarchies.
- Per-pane reading position persistence — switching modules and
  coming back returns to the last-read entry; same across app
  restarts.
- Section-heading entries (no body, only sub-entries) get a hint
  pointing the user to the TOC.

### Navigation

- Ctrl+L quick jump (`Goto: John 3:16`, abbreviations supported).
- Alt+←/→ for chapter; Alt+↑/↓ for book.
- Home / End for first / last verse of current chapter.
- Ctrl+1 / Ctrl+2 / Ctrl+Tab for pane focus.
- Ctrl++ / Ctrl+- for font size; Ctrl+scroll and touchpad pinch
  for the same.
- Mouse wheel over the title button cycles chapters.
- Right-click a chapter in the picker to slide over to a verse
  picker for that chapter.
- Recent-passages menu (header clock icon, 10 distinct passages,
  persistent across sessions).

### State

- Per-pane scroll position restored on next launch.
- Per-pane Generic Book reading position restored on next launch
  and across module switches.
- Window size, maximized state, split-pane mode, last book /
  chapter, and pane modules all persisted.
- All data lives under XDG locations
  (`$XDG_{CONFIG,DATA,CACHE}_HOME/bible-reader/`). One-shot
  migration moves legacy in-tree state out on first launch.

### Module Manager

- Three tabs: SWORD modules, Open Databases (OpenBible cross-refs
  + topics, Dodson Greek), eBible.org translations.
- Module picker has language chips, per-module info popover, and
  free-text filtering.

### Internals

- 124 pytest tests across `sword_bridge`, `open_data`,
  `annotations`, `reading_plans`. GTK-side code verified by
  running the app.
- Performance audit pass (release-blocker hot paths): eBible SQLite
  thread-local singleton, BiblePane module-language memoization,
  SearchPanel display cap at 500 rows, settings.put debounce,
  tag-table bounded per render.

### Packaging

- Flatpak manifest for `page.codeberg.andresmessina.Scriptura`
  is checked in but the SWORD-Python binding integration step is
  pending Flathub-maintainer help. See `flatpak/STATUS.md`.

### Known limitations

- Generic Books cannot be searched (Whoosh indexes verse-keyed
  modules).
- Annotations and bookmarks are not yet extendable to genbook
  entries.
- Some long-form dictionaries (Webster's 1913) ship HTML markup
  that renders fine but isn't perfectly typeset.
- Module Manager doesn't filter out Maps / Images or
  "Cults / Unorthodox / Questionable Material" categories — they
  can be installed but won't render in panes.
