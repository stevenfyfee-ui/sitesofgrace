# Search, AI discovery and analytics

How Sites of Grace tells Google, Bing and AI search tools (ChatGPT search, Perplexity, Claude,
Gemini, Copilot) what each page is, and how Google Analytics 4 is gated. None of this renders on a
page: it lives in `<head>`, JSON-LD, response headers, robots.txt, the sitemap, /llms.txt, redirects,
settings and management commands.

Code: `core/seo.py` (all the rules), `core/templatetags/seo_tags.py` (`{% seo_head %}`,
`{% ga_snippet %}`), `sitesofgrace/templates/includes/_seo_head.html`, `core/sitemaps.py`,
`core/discovery.py` (llms.txt, IndexNow), `core/analytics.py` + `static/js/sog-analytics.js` (GA4).
Tests: `core/tests/test_seo.py`.

## Settings > SEO & sharing

A per-site setting (Wagtail admin, Settings > SEO & sharing):

| Field | What it does |
|---|---|
| Default share image | The link-preview image (og:image) for any page without an image of its own. 1200x630 works best. Never shown on the site. `manage.py seo_share_image` uploads the brand card (`core/seo_assets/default-share-image.png`, built by `tools/build_share_image.py`) and sets it here if empty. |
| Share images by section | Optional images for Marian, Eucharistic, Saints & Tombs, Holy Land, Shrines, Routes, Saints, Blog and Future Saints pages (the sites in that category and its directory page). Each falls back to the default. |
| Organization logo | The logo in the homepage's Organization data. Falls back to the site logo (Settings > Site settings), then the default share image. |
| Same as | The site's official social profiles, one URL per line. Added to the Organization data as `sameAs`. |
| Google / Bing site verification | The content value of the verification meta tag. Output on the homepage only. The env vars `GOOGLE_SITE_VERIFICATION` / `BING_SITE_VERIFICATION` win if set. |

## Titles

- Every page: `<SEO title, or title> | Sites of Grace`. When that would pass 60 characters the
  suffix is dropped; the page name itself is never cut. `manage.py seo_report` lists pages whose
  name alone is over 60, so an editor can set a shorter SEO title.
- Future Saints: `<title> | Future Saints | Sites of Grace`, trimmed the same way.
- Homepage: its SEO title as is (set to "Sites of Grace | Catholic Pilgrimage Map, Shrines & Sacred
  Sites" by `seo_page_text`), else that text.
- A template can still override the title, description or robots directive with the `title`,
  `meta_description` and `robots` blocks (the gallery, planner and search pages do).

## Meta description

The first non-empty of, in order:

1. **Search description** (Promote tab), which always wins
2. `summary_short` (sacred sites, trails)
3. `significance` (saints)
4. `excerpt` (blog), `intro`, `lede` (learn), `teaser` (directories), `hero_intro`, `subtitle`
5. the first paragraph of the body

Plain text, whitespace collapsed, at most 160 characters, cut at a sentence end or a word boundary
(with an ellipsis), never mid-word. If all are empty: the site summary from Site settings. Never
empty on a public page.

**To override any page:** open it in the admin, Promote tab, and fill in *Title tag* (SEO title)
and/or *Search description*. Publish.

## Canonical, Open Graph, robots

- **Canonical:** the Wagtail Site's root URL (`https://sitesofgrace.com`) plus the path. The query
  string is dropped, except `?page=N` on real pagination. /plan/ always canonicals to /plan/.
  Omitted on noindex pages, except /plan/ with a plan in its query string (noindex, canonical
  /plan/, as before this change).
- **Open Graph / Twitter:** og:title, og:description, og:url, og:type (article for blog posts and
  learn articles, website otherwise), og:site_name, og:locale en_US, og:image (+ width, height,
  alt), twitter:card summary_large_image. og:image is the page's own Wagtail image as a 1200x630
  JPEG rendition, else the section share image, else the default. Hotlinked images (Wikimedia
  portraits) are never used.
- **Robots meta:** `index, follow, max-image-preview:large` everywhere, except:

| Where | Directive |
|---|---|
| /pilgrims/ and /accounts/ (these also send `X-Robots-Tag: noindex, nofollow`) | noindex, nofollow |
| /passport/, /journey/, shared trips, /plan/ with a query string, Wagtail previews | noindex, nofollow |
| /search/ | noindex, follow |
| A pilgrim photo gallery with no approved photos (it becomes indexable by itself once one is approved) | noindex, follow |
| My Trips, and the Contact and Support thank-you states | noindex |
| Future Saints search, and all of Future Saints while its switch is not "on" | noindex,nofollow |

Where a page already had a robots value before this change (My Trips, the thank-you states, Future
Saints), it is kept byte for byte.

## Structured data (JSON-LD)

One `<script type="application/ld+json">` per page holding an `@graph`, built in Python and escaped
like Django's `json_script`. Only properties we store are included; nothing is invented.

| Page | Types |
|---|---|
| Homepage | WebSite (with a SearchAction to /search/?query=), Organization (name, url, logo, support@sitesofgrace.com, sameAs), WebPage |
| Sacred site | TouristAttraction, plus Church for Shrine & Basilica, or PlaceOfWorship where Worship status is set. name, description, url, image (own Wagtail image only), geo, address (locality, country code), isAccessibleForFree only when Admission is exactly "Free", and about → the associated saint. Church status appears only in the description, never as a rating. |
| Saint | Person: name, description, url, image (portrait, Wagtail image only). No birth/death dates (born/died are free text). |
| Learn article | Article. Blog post: BlogPosting (headline, dates, author: the named person, else the Organization; image, description, mainEntityOfPage) |
| Trail | TouristTrip with an itinerary ItemList of its stop pages, in route order |
| Destination hub | TouristDestination + ItemList of its sites |
| Directory pages, destinations index, blog index, /interactive-map/ | CollectionPage with an ItemList of the live child pages (the map lists every live site) |
| Contact / Our Story / everything else | ContactPage / AboutPage / WebPage |
| Future Saints | WebPage + BreadcrumbList only (no Person or Product markup) |
| Pilgrim photo gallery (with photos) | ImageGallery |

Every page except the homepage also gets a BreadcrumbList from its live ancestors.

## Crawl control and AI discoverability

- **robots.txt:** Allow /, `Allow: /plan/$`, Disallow /plan/ (with a query), /search/, /go/,
  /journey/, /passport/, /admin/. /accounts/ and /pilgrims/ stay crawlable on purpose so crawlers
  can see their noindex header. No AI crawler is blocked; a comment line says so.
- **sitemap.xml:** live, public pages only (drafts never), lastmod from last_published_at, an
  `<image:image>` entry for pages with their own Wagtail image, and nothing that is noindex by path.
- **/llms.txt:** a Markdown guide for AI assistants, built from live pages (cached 1 hour): a short
  description, then Marian apparitions, Eucharistic miracles, Saints & tombs, Holy Land, Shrines &
  basilicas, Pilgrimage routes, Learn, Blog, Destinations, Plan a pilgrimage, Future Saints (for
  children) and policies, each page with its one-line summary. **/llms-full.txt is not served:** the
  full text of the site measured about 1.2 MB, well over the ~500 KB budget. There is no "Editorial
  approach" page yet; llms.txt lists one automatically once a live page with the slug
  `editorial-approach` exists.
- **IndexNow** (Bing, which feeds ChatGPT search and Copilot; also Yandex and others): set the env
  var `INDEXNOW_KEY` (8-128 letters, digits or dashes) on the web component. The key is served at
  `/<key>.txt`. Publishing or unpublishing a page queues its URL; a background thread posts the
  batch to api.indexnow.org with a 3-second timeout. A failure only logs a warning and never blocks
  publishing. One-time push of every sitemap URL: `manage.py indexnow_submit --all --dry-run`,
  then without `--dry-run`.

## Management commands (all with --dry-run)

| Command | Does |
|---|---|
| `seo_share_image` | Uploads the default share image once and sets it in SEO & sharing (only if empty). |
| `seo_page_text` | Applies the reviewed homepage SEO title/description and the shortened legal-page descriptions in `core/seo_assets/page_text_2026-12.json`, as new revisions by the admin user. Skips any field that changed since, and any page with an unpublished draft. |
| `seo_redirects` | Repoints menu items off the empty /about/ page to Our Story (keeping the link text "About"), adds 301s /map/ → /interactive-map/ and /about/ → /our-story/, points the old /store redirect at the Store page, deletes /contact → contact-old, and unpublishes /about/ (kept in the tree). |
| `seo_report` | Read-only: duplicate titles and descriptions, titles over 60, empty descriptions, pages without exactly one `<h1>`, and likely duplicate sacred-site pages (same summary, same coordinates within ~100 m, same name). |
| `indexnow_submit --all` | One-time IndexNow push of the sitemap. |
| `legal_draft_from_md` | Saves a draft revision (never publishes) of a live legal page from its Markdown, with a new effective date, after printing a diff against the live text. |

## Google Analytics 4

Off unless `GA_MEASUREMENT_ID` (G-XXXXXXX) is set. `{% ga_snippet %}` (adult base.html only;
future_saints/base.html never includes it) renders a JSON config and the self-hosted loader
`static/js/sog-analytics.js` only when **all** of these hold (`core/analytics.py`):

- the host is sitesofgrace.com (or www), DEBUG is off, and it is not a Wagtail preview
- the visitor is not staff or a superuser
- the path is not under /future-saints/ (children: never), /accounts/, /admin/, /django-admin/,
  /pilgrims/, /passport/, /journey/, /plan/t/ (shared trips), /plan/trips/ (saved trips), or a
  /support/ checkout return (`?thanks=` / `?session_id=`)
- the request has no `Sec-GPC: 1` header

In the browser the loader stops if `navigator.globalPrivacyControl` is set, and otherwise loads
gtag.js after first paint with:

- `allow_google_signals: false`, `allow_ad_personalization_signals: false`
- Consent Mode v2: all four signals denied by default in the EEA, UK and Switzerland (GA then runs
  cookieless there); elsewhere analytics_storage granted and ad_storage, ad_user_data,
  ad_personalization denied
- page_location and page_referrer sent without query strings (no search words or plan parameters)

Events (no personal data: no emails, names, free text or user ids):

| Event | When | Parameters |
|---|---|---|
| outbound_click | a link to /go/tour/, /go/lodging/, Amazon, or a shrine's official website | link_type (tour, lodging, amazon, official_site); link_domain for official sites |
| newsletter_signup / waitlist_signup / group_trip_interest | the form is submitted | none |
| support_checkout_start | the Support form is submitted | amount_bucket only (under_10, 10_24, 25_49, 50_99, 100_plus) |
| plan_trip_add_stop / plan_trip_share / plan_trip_print | the planner's add, share, print controls | none |
| map_pin_open | a pin's popup opens on a map | site_slug |
| site_search | the site search form is submitted | query_length only, never the text |

**In GA (admin):** set data retention to 14 months (Admin > Data collection and modification >
Data retention), leave Google signals off, and do not link Google Ads. The policies (Privacy Policy
section 6, Cookies & Tracking Notice) describe exactly this setup; change them together.

## Follow-ups

- **Wikidata IDs:** SaintPage has a `wikidata_id` field, but 0 of 212 live saints have one. Fill it
  from the Wikidata harvest's enrichment.csv; once filled, add `sameAs: https://www.wikidata.org/
  wiki/<QID>` to the Person data in `core/seo.py`.
- **Future Saints research sheet:** saint profiles have two `<h1>`s (the page title and the hidden
  print sheet's title). The print sheet's CSS targets `h1`, so changing the tag alone would change the
  printed sheet; left as is.
- Likely duplicate sacred-site pages: see `seo_report`.
