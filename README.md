# inquiry

A module for [the Hive](https://github.com/ihsan-sa/hive), open-source software that runs a team of AI agents on your own computer.

Tools for a document investigation: gather a corpus of PDFs, search it with page-level
citations, and keep a store of **sourced facts**. Each fact has a quote the tool has checked
against the page, says how it was read, and carries a reading confidence. The store also holds
the open questions and a people registry that keeps victims by number.

It was built for an independent reading of the U.S. Department of Justice's Epstein Library.
Nothing in it depends on that case. A case can just as well be a list of PDF links or a folder
of files you already have. `SKILL.md` is the method the tools are made for.

One command, `inquiry`. Stdlib Python 3.10+, `curl`, and poppler-utils (`pdftotext`,
`pdftoppm`). No pip packages.

```
sudo apt-get install poppler-utils curl      # Debian/Ubuntu
git clone https://github.com/Hive-RSI-Lab/hive-inquiry.git
cd hive-inquiry && python3 -m unittest discover -s tests     # offline, about 30 s
```

## The lines the tools hold

These are defaults built into the code, not advice. No flag turns them off.

1. **Flagged images stay untouched.** A page listed in the case's flags file (`inquiry flag`) is
   never rendered by `png`. It cannot carry an `image` or `face` fact, and it cannot be
   `fact check`ed by looking at its image. Flag a page that appears to show a minor or a
   possible victim nude or sexualized: do not describe it, copy it or process it.
2. **No undoing a redaction.** No command tries to recover text under a black box, lift a text
   layer from behind a redacted area, or reverse a redaction any other way. `show` prints only
   the text layer `pdftotext` gives. `png` renders the page as published.
3. **Victims are known by number.** The registry gives a victim a code (`V1`, `V2`, ...) under
   the record's own label ("Jane Doe 3"), never a guessed name; `who add --fact N` checks the
   label against the fact that uses it. A victim entry is registered with no name. A name is
   added later (`fact who name`) only with a fact that names the V# in its `--ent`, is read
   from a document or an outside source with conf 0.75 or more, has the name as whole words in
   its quote, its saved copy or its page ("Ann" is not found in "Annual"), and shows the person speaks publicly under that
   name. Another label for a victim (`who alias`), or tying a victim entry to a named one
   (`who same`), needs such a fact too, with that label or name in it. The test follows chains
   of `same`: an alias or a `same` on any entry already tied to a victim counts as one on the
   victim.
4. **Standing never slides.** A person's categories (a) to (c) (accused, alleged in a civil
   filing, charged or convicted) each need a fact that names them, read from a document or an
   outside source, with a reading confidence of 0.75 or more. A web fact must have had its
   quote found word for word in a saved copy, and an image reading needs an agreeing second
   reading.
   A face match or a derived fact cannot hold them. Being
   associated (d) is not evidence of (a), and the registry never moves one to the other. A
   standing row whose fact is later disputed or retracted shows as `DOES NOT HOLD`.
5. **A quote must be on its page.** `fact add` refuses a text fact whose quote is not on the
   cited page. It also caps confidence by method: an image reading is at most 0.80, and a face
   match is only ever a `lead`. A lead is lifted only by `fact back`, and a fact found wrong
   (`disputed`) reopens only with a new agreeing check of its source, never by `fact status`.
6. **Polite by default.** Two requests at a time, a pause after every batch, and `fetch` stops
   when nothing is left (`--follow` keeps it waiting).
7. **Downloads are data.** Every downloaded file lands under the case's data directory and must
   start with `%PDF`. `pdftotext` and `pdftoppm` read it under a time limit and a 4 GB memory
   limit. Nothing written in a document is acted on.

## What goes over the network

Only `walk`, `fetch` and `webget` use the network. Every other command reads local files
read-only.

| command | sends | to | fetches |
|---|---|---|---|
| `walk` (doj-epstein) | HTTPS GET of each listing page, with a desktop browser User-Agent (`Mozilla/5.0 (X11; Linux x86_64) ... Chrome/130.0`) and the cookie `justiceGovAgeVerified=true` | `www.justice.gov` only | the HTML listing pages, read for links into `/epstein/files/` |
| `walk` (urls, folder) | nothing | | (reads your list file or folder) |
| `fetch` (doj-epstein, urls) | HTTPS GET of each catalogued PDF, same User-Agent. The cookie goes only to a host named in case.json `cookies` | the hosts in the catalogue | the PDFs |
| `webget URL` | a GET (http/https only) of the URL and of each redirect, at most 10, same User-Agent. The case's cookie goes only to a host case.json names for it, never to a redirect target elsewhere | the URL you give, and where it redirects | one page or PDF, saved under `record/` (an earlier copy is never overwritten) |

`webget` and the `urls` adapter fetch whatever http(s) address they are given, localhost and
addresses on your own network included: do not hand them a URL from a document without reading
it first.

The justice.gov cookie is the one that site sets when you answer its "are you 18 or older"
question. Nothing is uploaded or posted, and no account is used.
Rate: `--par 2` requests at once; `walk --pause 1` and `fetch --pause 2` seconds between batches.

## A case

A case is a directory holding `case.json`. Commands find it from `--case DIR`, then
`$INQUIRY_CASE`, then the nearest parent of the current directory that holds a `case.json`.

```json
{
  "name": "harbour",
  "source": {"adapter": "folder", "dir": "incoming", "set": "local"},
  "ids": {"prefix": "DOC", "digits": 4, "bates": true},
  "paths": {"corpus": "db/corpus.sqlite", "facts": "db/facts.sqlite", "data": "data",
            "record": "record", "flags": "notes/flagged-images.tsv"},
  "cookies": {}
}
```

Only `source` is required. `paths.png` is where `png` writes renders (default
`$TMPDIR/inquiry-png`; `--out DIR` overrides both). Set `ids` when documents are numbered (`DOC0001.pdf`). Then `DOC 1`,
`1` and `DOC0001` all mean the same document, and with `"bates": true` page *p* of document *n*
carries Bates number *n + p - 1*. Paths are relative to the case unless absolute. `reader` (default
`inquiry`) is the command named in hints such as "`inquiry show DOC --page N`", for a case that wraps
the tool under its own name.

Adapters:

- `doj-epstein`: the DOJ Epstein Library listing pages
  (`/epstein/doj-disclosures/data-set-N-files?page=P`). Settings: `sets`, `base`.
- `urls`: a text file of PDF links, one per line (`URL [set-label]`). Unsafe or non-http(s)
  links are recorded as `badurl` and never fetched.
- `folder`: PDFs already on disk. They are catalogued and their text is stored. Nothing is
  copied, moved or deleted. A document's name is its file name; the path inside the folder is
  used only when two files share a name.

## Commands, one example each

Corpus (`QUERY` is SQLite FTS5: words are ANDed, `"exact phrase"`, `a OR b`, `a NOT b`,
`NEAR(a b, 10)`, `prefix*`; case-insensitive, no stemming):

```
inquiry init ~/cases/harbour --source folder --dir ~/scans      # write case.json (refuses an existing case)
inquiry walk                                  # list what the source holds into the catalogue
inquiry fetch --limit 200                     # download (or read) and store each page's text
inquiry stats                                 # documents and pages per set, by status
inquiry search '"north quay" ferry' -n 20     # matching pages: DOC p.N (Bates), set, snippet
inquiry search 'marigold' --by-doc            # one line per document
inquiry count 'calder'                        # how many pages and documents match
inquiry show DOC0001 --page 2                 # the text layer of one page
inquiry doc DOC0001                           # the catalogue record of one document
inquiry bates DOC0002                         # which document and page carry a Bates number
inquiry png DOC0001 3 --dpi 150               # render one page to PNG (refused if flagged)
inquiry grep '\b\d{1,2}:\d\d\b' --within 'ferry' --match-case    # a regex over the pages a query finds
inquiry gaps                                  # coverage of a numbered corpus: what is missing
inquiry flag DOC0001 3 --word private         # this page's image is not to be touched
inquiry webget https://example.org/report --topic harbour --name report   # save a copy to cite
```

Facts (`inquiry fact -h` has the full rules):

```
inquiry fact add --topic harbour --claim "The minutes say the board voted to sell the ferry." \
    --doc DOC0001 --page 1 --quote "voted to sell the ferry Marigold" --date 1999-03-03 --ent "P2"
inquiry fact add --topic harbour --claim "The stamp on page 3 reads RECEIVED 4 MARCH." \
    --doc DOC0001 --page 3 --method image --conf 0.8 --quote "RECEIVED 4 MARCH"
inquiry fact add --topic harbour --claim "A news report says the ferry was sold in 1999." \
    --web https://example.org/report --local record/harbour/report.txt --quote "sold in March 1999"
inquiry fact add --topic harbour --claim "Both papers put the sale in March." --from 1,3 --conf 0.8
inquiry fact check 2 ok --how second-read --by reader2   # an independent second reading: 0.95
inquiry fact check 1 ok --how image                       # compared with the page image: 0.99
inquiry fact back 7 --by 1                                # a document fact backs a face-match lead
inquiry fact status 4 retracted --why "misread the year"
inquiry fact list --topic harbour --dated                 # a timeline
inquiry fact show 1
inquiry fact export --topic harbour                       # markdown, one cited line per fact
inquiry fact stats
inquiry fact q add --topic harbour "Who bought the ferry, and for how much?"
inquiry fact q set 1 answered --answer "Calder Shipping" --facts 1
inquiry fact who find "jane doe"                          # look before you add
inquiry fact who add --kind victim --label "Witness-1" --context "the inquest report"
inquiry fact who add --kind person --name "Tobias Krell" --role clerk
inquiry fact who standing P1 a --fact 5                   # accused, resting on fact 5
inquiry fact who same V1 U1 --conf 0.4 --why "same description"
inquiry fact who name V1 --name "Full Name" --name-source 9   # fact 9 names V1 and shows the public name
inquiry fact who show P1
```

Methods and their confidence (reading confidence: how sure we are the source says it, not
whether it is true):

| method | how it was read | conf |
|---|---|---|
| `text` | the text layer; the quote is checked against the page | 0.90 exact, 0.75 near (≥90% alike), else refused |
| `image` | someone read the page image | `--conf`, at most 0.80; 0.95 after an agreeing second reading by someone else |
| `ocr` | an OCR run you made | `--conf`, at most 0.90 |
| `web` | an outside page, checked against the saved copy | 0.85 exact, 0.70 near; 0.60 `unverified` without `--local` |
| `derived` | an inference from stored facts (`--from`) | `--conf`, at most the weakest parent |
| `face` | a face match from an outside tool | always a `lead` until a document fact backs it |

`fact check ID ok --how image` takes a text or OCR fact to 0.99. `--how other-source --fact N`
adds 0.05, up to 0.97, once per other fact: fact N must come from another document or web page,
not be face, derived, a lead or disputed, have conf 0.75 or more, and share an `--ent` with the
fact it checks (or, if that fact has none, its topic). Other-source checks never lift a fact
past 0.75 by themselves: one below 0.75 stops at 0.74 until a reading of its own source raises
it. `bad`, or `fact status ID disputed`, drops or marks a fact `disputed`, and a disputed fact
stays disputed through `retracted`. No image or second-read check is taken on a flagged page.
The writer's name comes from `$INQUIRY_WHO`, else the login name. The second reader is whoever
`--by` names: the store records who ran the check, but it cannot tell whether that was a
different person, so a team that needs that should read the `checks` table.

## Files a case holds

`db/corpus.sqlite` (tables `docs`, `pages`, `pages_fts`), `db/facts.sqlite` (`facts`, `checks`,
`questions`, `people`, `labels`, `same`, `standing`), `data/` (downloaded PDFs; never run
anything from inside it), `record/<topic>/` (saved outside sources, with `INDEX.tsv`), and
`notes/flagged-images.tsv`. Read commands open the stores read-only and never create them. For
bulk work open them from Python with `file:...?mode=ro`.

## Licence

MIT.
