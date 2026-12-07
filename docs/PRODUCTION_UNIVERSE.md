# Production universe

On 2026-10-09, the user selected these 50 distinct ticker symbols for the initial
production universe. Preserve the supplied order. This supersedes the unresolved
universe choice; approximately 500 companies remains a v0 capacity target.

The current reviewed universe contains **248 companies** in one consolidated
[`infra/seed/companies.prod.json`](../infra/seed/companies.prod.json) file. It lists
the original 50 first, followed by the 22 October 15 additions, the 20 October 26
additions and the 156 December 4 additions below, with no duplicate CIKs or tickers.
DynamoDB remains the running service's source of enabled companies;
editing this file alone does not update production.

## Initial selected symbols

```text
DAL
GLDG
HOVR
NRIX
JPM
JNJ
GS
WFC
UNH
C
DPZ
ACI
AZZ
FBK
ASML
BAC
MS
BLK
PGR
FAST
STT
HOMB
TSM
SCHW
PLD
BNY
USB
PNC
MRSH
IBKR
ERIC
JBHT
WIT
AA
FHN
CBSH
CMC
INDB
CNS
SFNC
TRV
TFC
MTB
CFG
RF
BANF
AMZN
AAPL
NVDA
META
```

## SEC identity mapping used for initial seeding

All 50 selected symbols matched exactly one row in the SEC's current
[ticker/CIK/name/exchange mapping](https://www.sec.gov/files/company_tickers_exchange.json).
All 50 CIKs are distinct and padded to ten digits. Names below preserve the
SEC conformed registrant names; runtime identity is CIK-based, not ticker-based.
This is a current identity snapshot, not a historical ticker mapping.

Source retrieved: `2026-10-10T01:00:08+00:00`; source Last-Modified:
`2026-10-09T20:52:29Z`. SHA-256 of the downloaded source:
`33b3998934205f0ce54c874470a41689ea5aaaba7d04c909f20976eb3e551ba4`.
Only the selected records are included in the seed input; the full SEC download
is kept outside the repository. SEC describes these associations in its
[EDGAR data guide](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)
and does not guarantee their accuracy or scope. Review the intended registrants
before applying the seed; no ticker substitutions or inferred aliases were used.

| Ticker | CIK | SEC registrant name | Exchange |
| --- | --- | --- | --- |
| DAL | `0000027904` | DELTA AIR LINES, INC. | NYSE |
| GLDG | `0001538847` | GoldMining Inc. | NYSE |
| HOVR | `0001930021` | New Horizon Aircraft Ltd. | Nasdaq |
| NRIX | `0001549595` | Nurix Therapeutics, Inc. | Nasdaq |
| JPM | `0000019617` | JPMORGAN CHASE & CO | NYSE |
| JNJ | `0000200406` | JOHNSON & JOHNSON | NYSE |
| GS | `0000886982` | GOLDMAN SACHS GROUP INC | NYSE |
| WFC | `0000072971` | WELLS FARGO & COMPANY/MN | NYSE |
| UNH | `0000731766` | UNITEDHEALTH GROUP INC | NYSE |
| C | `0000831001` | CITIGROUP INC | NYSE |
| DPZ | `0001286681` | DOMINOS PIZZA INC | Nasdaq |
| ACI | `0001646972` | Albertsons Companies, Inc. | NYSE |
| AZZ | `0000008947` | AZZ INC | NYSE |
| FBK | `0001649749` | FB Financial Corp | NYSE |
| ASML | `0000937966` | ASML HOLDING NV | Nasdaq |
| BAC | `0000070858` | BANK OF AMERICA CORP /DE/ | NYSE |
| MS | `0000895421` | MORGAN STANLEY | NYSE |
| BLK | `0002012383` | BlackRock, Inc. | NYSE |
| PGR | `0000080661` | PROGRESSIVE CORP/OH/ | NYSE |
| FAST | `0000815556` | FASTENAL CO | Nasdaq |
| STT | `0000093751` | STATE STREET CORP | NYSE |
| HOMB | `0001331520` | HOME BANCSHARES INC | NYSE |
| TSM | `0001046179` | TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD | NYSE |
| SCHW | `0000316709` | SCHWAB CHARLES CORP | NYSE |
| PLD | `0001045609` | Prologis, Inc. | NYSE |
| BNY | `0001390777` | Bank of New York Mellon Corp | NYSE |
| USB | `0000036104` | US BANCORP DE | NYSE |
| PNC | `0000713676` | PNC FINANCIAL SERVICES GROUP, INC. | NYSE |
| MRSH | `0000062709` | MARSH & MCLENNAN COMPANIES, INC. | NYSE |
| IBKR | `0001381197` | Interactive Brokers Group, Inc. | Nasdaq |
| ERIC | `0000717826` | ERICSSON LM TELEPHONE CO | Nasdaq |
| JBHT | `0000728535` | HUNT J B TRANSPORT SERVICES INC | Nasdaq |
| WIT | `0001123799` | WIPRO LTD | NYSE |
| AA | `0001675149` | Alcoa Corp | NYSE |
| FHN | `0000036966` | FIRST HORIZON CORP | NYSE |
| CBSH | `0000022356` | COMMERCE BANCSHARES INC /MO/ | Nasdaq |
| CMC | `0000022444` | COMMERCIAL METALS Co | NYSE |
| INDB | `0000776901` | INDEPENDENT BANK CORP | Nasdaq |
| CNS | `0001284812` | COHEN & STEERS, INC. | NYSE |
| SFNC | `0000090498` | SIMMONS FIRST NATIONAL CORP | Nasdaq |
| TRV | `0000086312` | TRAVELERS COMPANIES, INC. | NYSE |
| TFC | `0000092230` | TRUIST FINANCIAL CORP | NYSE |
| MTB | `0000036270` | M&T BANK CORP | NYSE |
| CFG | `0000759944` | CITIZENS FINANCIAL GROUP INC/RI | NYSE |
| RF | `0001281761` | REGIONS FINANCIAL CORP | NYSE |
| BANF | `0000760498` | BANCFIRST CORP /OK/ | Nasdaq |
| AMZN | `0001018724` | AMAZON COM INC | Nasdaq |
| AAPL | `0000320193` | Apple Inc. | Nasdaq |
| NVDA | `0001045810` | NVIDIA CORP | Nasdaq |
| META | `0001326801` | Meta Platforms, Inc. | Nasdaq |

## Reviewed seed and maintenance

[`infra/seed/companies.prod.json`](../infra/seed/companies.prod.json) is the
consolidated create-only loader input for all 248 reviewed companies,
targeting account `559007813222`, `us-east-1`, `finbot-prod-companies`.
Each item contains repository schema version and enabled-index marker; every Put
requires `attribute_not_exists(cik)`. This input cannot overwrite an existing CIK.
The original 50 and October 15 additions were applied in separate transactions;
the October 26 and December 4 additions were applied with the additive loader.
All records are consolidated locally. Use the additive loader after appending
reviewed new records to this single file:

```bash
.venv/bin/python scripts/load_companies.py --profile default
```

It inserts missing CIKs and skips existing records with a successful exit, so the
file can be loaded repeatedly. Existing names, symbols, enabled states and other
attributes remain unchanged; mismatches are reported. Removing records from the
file does not disable or delete them in DynamoDB. The loader validates all input
before AWS access, checks the account from the table ARN, and conditionally creates
each missing row. Identical duplicates collapse; conflicting duplicates reject
the input. A failed/interrupted partial load can resume with the same command.
`--dry-run` reports missing/existing records without writes.

The JSON retains its create-only transaction-shaped format for compatibility.
The consolidated input exceeds the 100-action transaction limit and must not be
submitted directly to `aws dynamodb transact-write-items`; routine additions use
the per-record loader instead. Its top-level transaction
token is ignored by the loader. The runtime reads the Companies table, not this
document/seed. See [operator details](DEPLOYMENT.md#company-universe).

On 2026-10-09 local time the original 50-company seed was applied and strong base-table verification
matched all 50 records, with no missing, extra or mismatched attributes. The enabled
index subsequently returned 50 records. Initial seeding is complete; it is not a
recurring readiness check. See [deployment procedures](DEPLOYMENT.md#company-universe)
for initial setup and [dated verification](DEPLOYMENT.md#last-recorded-verification)
for service delivery evidence.

The first ordered `text` block is read by `tests/unit/test_production_seed.py`
to verify the original 50 entries in the consolidated seed against the independently
selected ticker list. Preserve its order/format when maintaining this document.
The mapping is a reviewed initial snapshot, not a live registry or historical
ticker mapping.

## October 15, 2026 additions

The user requested 23 symbols on October 15 (America/Los_Angeles). `META` was
already enabled and is retained once. The following 22 new companies extend the
reviewed universe to **72 enabled companies**. The original ordered 50-company
list is preserved as the first 50 entries in the consolidated seed.

| Ticker | CIK | SEC registrant name | Exchange |
| --- | --- | --- | --- |
| NFLX | `0001065280` | NETFLIX INC | Nasdaq |
| RTX | `0000101829` | RTX Corp | NYSE |
| MMM | `0000066740` | 3M CO | NYSE |
| COF | `0000927628` | CAPITAL ONE FINANCIAL CORP | NYSE |
| GM | `0001467858` | General Motors Co | NYSE |
| NOC | `0001133421` | NORTHROP GRUMMAN CORP /DE/ | NYSE |
| UAL | `0000100517` | United Airlines Holdings, Inc. | Nasdaq |
| HAL | `0000045012` | HALLIBURTON CO | NYSE |
| TSLA | `0001318605` | Tesla, Inc. | Nasdaq |
| LRCX | `0000707549` | LAM RESEARCH CORP | Nasdaq |
| PM | `0001413329` | Philip Morris International Inc. | NYSE |
| SAP | `0001000184` | SAP SE | NYSE |
| IBM | `0000051143` | INTERNATIONAL BUSINESS MACHINES CORP | NYSE |
| ABT | `0000001800` | ABBOTT LABORATORIES | NYSE |
| T | `0000732717` | AT&T INC. | NYSE |
| PG | `0000080424` | PROCTER & GAMBLE Co | NYSE |
| UNP | `0000100885` | UNION PACIFIC CORP | NYSE |
| WDC | `0000106040` | WESTERN DIGITAL CORP | Nasdaq |
| SPOT | `0001639920` | Spotify Technology S.A. | NYSE |
| HON | `0000773840` | HONEYWELL INTERNATIONAL INC | Nasdaq |
| AXP | `0000004962` | AMERICAN EXPRESS CO | NYSE |
| INFY | `0001067491` | Infosys Ltd | NYSE |

All 23 requested symbols matched exactly one row in the SEC
[ticker/CIK/name/exchange mapping](https://www.sec.gov/files/company_tickers_exchange.json).
The 22 new CIKs are distinct and disjoint from the existing universe. Retrieved
`2026-10-16T00:22:02.770247+00:00`; source Last-Modified
`2026-10-15T13:39:20Z`; source SHA-256:
`d04923d674c6d0084dc56e67efd9cb5756f965366affe9d3e18d38b379ffd45f`.

The 22 additions were applied as a separate create-only transaction, preserving
the requested order after omitting the existing META record. Strong verification
at `2026-10-16T00:23:28.861765Z` (October 15 locally) matched all 72 records exactly,
including all 50 unchanged original records. The additions are now included in
`infra/seed/companies.prod.json`; the separate additions file has been removed.
The consolidated file uses a new request token because its transaction contents
differ from both applied requests. Use the loader for repeat loads; do not replay
the raw transaction as a readiness check.

The enabled-company index subsequently returned all 72 CIKs. The running service's
Yahoo refresh at `2026-10-16T00:23:53.035186Z` included all 72 companies, confirming
runtime pickup without restart. It failed with `IncompleteCalendarSnapshot`;
CloudWatch shows the same error before this update (including `00:10:34Z`). The
last successful calendar refresh remained `2026-10-13T14:48:45.962504Z` for the
original scope. This pre-existing provider issue does not disable safety polling;
the universe update does not establish fresh calendar coverage.

Normal five-minute runtime reloads discover company changes without an image
release or restart. Calendar observations for additions arrive with the next
scheduled full Yahoo refresh; an already running refresh loop retains its daily
deadline. Until then, companies without expectations use safety polling. A restart
would refresh mismatched scope, but is not needed to enable filing discovery.
The fixed inclusive `2026-10-06T04:00:00Z` acceptance cutoff also applies to these
newly enabled companies. No historical submissions traversal is introduced.

The calendar-only diagnostic reads the consolidated file directly, covering all
248 reviewed companies without applying any DynamoDB writes:

```bash
.venv/bin/python -m finbot_ingestion.calendar.check \
  --companies-file infra/seed/companies.prod.json --days 30 \
  --output /private/tmp/finbot-calendar-check-NEW-ID.json
```

The finite Fargate `--deployment-check` still requires its original reviewed
50-company count. It is not a current expanded-universe readiness check; review
and update that diagnostic's expected scope before using it against the expanded universe.

## October 26, 2026 additions

The user requested 23 symbols in this order:

```text
V
KO
UNH
NVS
BA
STX
GLW
FCX
UPS
MSFT
TSLA
IBM
TMUS
ADP
FDX
INTC
MO
SBUX
COIN
LYV
CZR
JBLU
RIVN
```

`UNH`, `TSLA` and `IBM` were already present and remain included once. The following
20 new companies extend the reviewed seed to **92 companies**. The previous 72
records retain their order and attributes; additions follow the supplied order.

| Ticker | CIK | SEC registrant name | Exchange |
| --- | --- | --- | --- |
| V | `0001403161` | VISA INC. | NYSE |
| KO | `0000021344` | COCA COLA CO | NYSE |
| NVS | `0001114448` | NOVARTIS AG | NYSE |
| BA | `0000012927` | BOEING CO | NYSE |
| STX | `0001137789` | Seagate Technology Holdings plc | Nasdaq |
| GLW | `0000024741` | CORNING INC /NY | NYSE |
| FCX | `0000831259` | FREEPORT-MCMORAN INC | NYSE |
| UPS | `0001090727` | UNITED PARCEL SERVICE INC | NYSE |
| MSFT | `0000789019` | MICROSOFT CORP | Nasdaq |
| TMUS | `0001283699` | T-Mobile US, Inc. | Nasdaq |
| ADP | `0000008670` | AUTOMATIC DATA PROCESSING INC | Nasdaq |
| FDX | `0001048911` | FEDEX CORP | NYSE |
| INTC | `0000050863` | INTEL CORP | Nasdaq |
| MO | `0000764180` | ALTRIA GROUP, INC. | NYSE |
| SBUX | `0000829224` | STARBUCKS CORP | Nasdaq |
| COIN | `0001679788` | Coinbase Global, Inc. | Nasdaq |
| LYV | `0001335258` | Live Nation Entertainment, Inc. | NYSE |
| CZR | `0001590895` | Caesars Entertainment, Inc. | Nasdaq |
| JBLU | `0001158463` | JETBLUE AIRWAYS CORP | Nasdaq |
| RIVN | `0001874178` | Rivian Automotive, Inc. / DE | Nasdaq |

All 23 symbols matched exactly one row in the SEC
[ticker/CIK/name/exchange mapping](https://www.sec.gov/files/company_tickers_exchange.json).
The 20 new CIKs are distinct and disjoint from the previous universe. Retrieved
`2026-10-26T23:13:00.972078+00:00`; source Last-Modified
`Fri, 23 Oct 2026 21:00:38 GMT`; source SHA-256:
`f5a8b5c09137999ca3815f91df8b97a3602f24d0818255001e38bc77aae9c472`. The full source is retained outside Git.

The additive loader inserted all 20 missing records and skipped the previous 72
with no existing-record differences. Strong base-table verification at
`2026-10-26T23:14:53.006Z` matched all 92 records exactly to the reviewed seed, including
all 72 unchanged original records, with no missing or extra companies. The
enabled-company index independently returned 92 records. Verification evidence is
retained outside Git at `/private/tmp/finbot-universe-20261026-production-verification.json`.

Normal five-minute company reloads pick up additions without a release or restart;
calendar observations wait for the next scheduled refresh. Runtime pickup and fresh
92-company calendar coverage were not verified by this data update. The fixed live
acceptance cutoff remains `2026-10-06T04:00:00Z`. No service restart or release was
performed.

## December 4, 2026 additions

The user supplied 216 ticker entries representing 210 distinct symbols. `SNPS`,
`AVGO`, `ADBE`, `COST`, `ORCL` and `MU` each appeared twice. Of the distinct
symbols, 53 were already enabled and are retained once. `BRK.B` is recorded as
`BRK-B`, matching the SEC mapping and Yahoo symbol convention; CIK remains the
stable issuer identity. The following 156 companies extend the reviewed seed to
**248 companies**, preserving all previous rows and the requested addition order.

`WBD` is excluded at the user's direction. It is absent from the current SEC
ticker mapping.
Its [October 6 merger-closing 8-K](https://www.sec.gov/Archives/edgar/data/1437107/000119312526415055/d200872d8k.htm)
reports the acquisition and removal of its common stock from Nasdaq. No successor
issuer is substituted automatically.

Identities were matched exactly once against the SEC's
[ticker/CIK/name/exchange mapping](https://www.sec.gov/files/company_tickers_exchange.json),
retrieved `2026-12-05T00:38:18.032482Z` (December 4 in America/Phoenix).
Source Last-Modified: `Fri, 04 Dec 2026 21:03:27 GMT`; source SHA-256:
`a64333df6113dceaa173695b7efae3bf1c19701838c2eb19f4e941f0789d9b5a`.
The full source and deduplication plan are retained outside Git under
`/private/tmp/finbot-universe-20261204-{sec,plan}.json`.

| Ticker | CIK | SEC registrant name | Exchange |
| --- | --- | --- | --- |
| TOL | `0000794170` | Toll Brothers, Inc. | NYSE |
| SNPS | `0000883241` | SYNOPSYS INC | Nasdaq |
| AZO | `0000866787` | AUTOZONE INC | NYSE |
| GME | `0001326380` | GameStop Corp. | NYSE |
| LULU | `0001397187` | lululemon athletica inc. | Nasdaq |
| AVGO | `0001730168` | Broadcom Inc. | Nasdaq |
| ADBE | `0000796343` | ADOBE INC. | Nasdaq |
| CHWY | `0001766502` | Chewy, Inc. | NYSE |
| CPB | `0000016732` | CAMPBELL'S Co | Nasdaq |
| COST | `0000909832` | COSTCO WHOLESALE CORP /NEW | Nasdaq |
| ORCL | `0001341439` | ORACLE CORP | NYSE |
| MU | `0000723125` | MICRON TECHNOLOGY INC | Nasdaq |
| ACN | `0001467373` | Accenture plc | NYSE |
| NKE | `0000320187` | NIKE, Inc. | NYSE |
| GIS | `0000040704` | GENERAL MILLS INC | NYSE |
| KMX | `0001170010` | CARMAX INC | NYSE |
| GOOG | `0001652044` | Alphabet Inc. | Nasdaq |
| SPCX | `0001181412` | SPACE EXPLORATION TECHNOLOGIES CORP | Nasdaq |
| ANT | `0002130357` | Anthropic, PBC | Nasdaq |
| LLY | `0000059478` | ELI LILLY & Co | NYSE |
| BRK-B | `0001067983` | BERKSHIRE HATHAWAY INC | NYSE |
| WMT | `0000104169` | Walmart Inc. | Nasdaq |
| AMD | `0000002488` | ADVANCED MICRO DEVICES INC | Nasdaq |
| XOM | `0002115436` | ExxonMobil Holdings Corp | NYSE |
| MA | `0001141391` | Mastercard Inc | NYSE |
| ABBV | `0001551152` | AbbVie Inc. | NYSE |
| CSCO | `0000858877` | CISCO SYSTEMS, INC. | Nasdaq |
| PLTR | `0001321655` | Palantir Technologies Inc. | Nasdaq |
| CVX | `0000093410` | CHEVRON CORP | NYSE |
| PANW | `0001327567` | Palo Alto Networks Inc | Nasdaq |
| MRK | `0000310158` | Merck & Co., Inc. | NYSE |
| HD | `0000354950` | HOME DEPOT, INC. | NYSE |
| GE | `0000040545` | GENERAL ELECTRIC CO | NYSE |
| CRWD | `0001535527` | CrowdStrike Holdings, Inc. | Nasdaq |
| CAT | `0000018230` | CATERPILLAR INC | NYSE |
| AMGN | `0000318154` | AMGEN INC | Nasdaq |
| TMO | `0000097745` | THERMO FISHER SCIENTIFIC INC. | NYSE |
| TXN | `0000097476` | TEXAS INSTRUMENTS INC | Nasdaq |
| AMAT | `0000006951` | APPLIED MATERIALS INC /DE | Nasdaq |
| ANET | `0001596532` | Arista Networks, Inc. | NYSE |
| DELL | `0001571996` | Dell Technologies Inc. | NYSE |
| DIS | `0001744489` | Walt Disney Co | NYSE |
| GILD | `0000882095` | GILEAD SCIENCES, INC. | Nasdaq |
| GEV | `0001996810` | GE Vernova Inc. | NYSE |
| MCD | `0000063908` | MCDONALDS CORP | NYSE |
| VZ | `0000732712` | VERIZON COMMUNICATIONS INC | NYSE |
| APH | `0000820313` | AMPHENOL CORP /DE/ | NYSE |
| KLAC | `0000319201` | KLA CORP | Nasdaq |
| PEP | `0000077476` | PEPSICO INC | Nasdaq |
| WELL | `0000766704` | WELLTOWER INC. | NYSE |
| NEE | `0000753308` | NEXTERA ENERGY INC | NYSE |
| DE | `0000315189` | DEERE & CO | NYSE |
| QCOM | `0000804328` | QUALCOMM INC/DE | Nasdaq |
| ADI | `0000006281` | ANALOG DEVICES INC | Nasdaq |
| PFE | `0000078003` | PFIZER INC | NYSE |
| DHR | `0000313616` | DANAHER CORP /DE/ | NYSE |
| COP | `0001163165` | CONOCOPHILLIPS | NYSE |
| TJX | `0000109198` | TJX COMPANIES INC /DE/ | NYSE |
| BX | `0001393818` | Blackstone Inc. | NYSE |
| ISRG | `0001035267` | INTUITIVE SURGICAL INC | Nasdaq |
| LMT | `0000936468` | LOCKHEED MARTIN CORP | NYSE |
| CRM | `0001108524` | Salesforce, Inc. | NYSE |
| VRTX | `0000875320` | VERTEX PHARMACEUTICALS INC / MA | Nasdaq |
| NET | `0001477333` | Cloudflare, Inc. | NYSE |
| MRVL | `0001835632` | Marvell Technology, Inc. | Nasdaq |
| SPGI | `0000064040` | S&P Global Inc. | NYSE |
| LOW | `0000060667` | LOWES COMPANIES INC | NYSE |
| BMY | `0000014272` | BRISTOL MYERS SQUIBB CO | NYSE |
| UBER | `0001543151` | Uber Technologies, Inc | NYSE |
| FTNT | `0001262039` | Fortinet, Inc. | Nasdaq |
| SCCO | `0001001838` | SOUTHERN COPPER CORP/ | NYSE |
| APP | `0001751008` | AppLovin Corp | Nasdaq |
| MCK | `0000927653` | MCKESSON CORP | NYSE |
| SYK | `0000310764` | STRYKER CORP | NYSE |
| PH | `0000076334` | Parker-Hannifin Corp | NYSE |
| NEM | `0001164727` | NEWMONT Corp /DE/ | NYSE |
| CME | `0001156375` | CME GROUP INC. | Nasdaq |
| SNDK | `0002023554` | Sandisk Corp | Nasdaq |
| BKNG | `0001075531` | Booking Holdings Inc. | Nasdaq |
| SO | `0000092122` | SOUTHERN CO | NYSE |
| CVS | `0000064803` | CVS HEALTH Corp | NYSE |
| MAR | `0001048286` | MARRIOTT INTERNATIONAL INC /MD/ | Nasdaq |
| ABNB | `0001559720` | Airbnb, Inc. | Nasdaq |
| REGN | `0000872589` | REGENERON PHARMACEUTICALS, INC. | Nasdaq |
| SNOW | `0001640147` | Snowflake Inc. | NYSE |
| MRNA | `0001682852` | Moderna, Inc. | Nasdaq |
| DUK | `0001326160` | Duke Energy CORP | NYSE |
| GD | `0000040533` | GENERAL DYNAMICS CORP | NYSE |
| MPC | `0001510295` | Marathon Petroleum Corp | NYSE |
| ICE | `0001571949` | Intercontinental Exchange, Inc. | NYSE |
| EQIX | `0001101239` | EQUINIX INC | Nasdaq |
| HCA | `0000860730` | HCA Healthcare, Inc. | NYSE |
| VLO | `0001035002` | VALERO ENERGY CORP/TX | NYSE |
| PWR | `0001050915` | QUANTA SERVICES, INC. | NYSE |
| WM | `0000823768` | WASTE MANAGEMENT INC | NYSE |
| CSX | `0000277948` | CSX CORP | Nasdaq |
| PSX | `0001534701` | Phillips 66 | NYSE |
| WAT | `0001000697` | WATERS CORP /DE/ | NYSE |
| MSI | `0000068505` | Motorola Solutions, Inc. | NYSE |
| EMR | `0000032604` | EMERSON ELECTRIC CO | NYSE |
| NOW | `0001373715` | ServiceNow, Inc. | NYSE |
| HWM | `0000004281` | Howmet Aerospace Inc. | NYSE |
| WMB | `0000107263` | WILLIAMS COMPANIES, INC. | NYSE |
| CMCSA | `0001166691` | COMCAST CORP | Nasdaq |
| RCL | `0000884887` | ROYAL CARIBBEAN CRUISES LTD | NYSE |
| CTAS | `0000723254` | CINTAS CORP | Nasdaq |
| MNST | `0000865752` | Monster Beverage Corp | Nasdaq |
| KKR | `0001404912` | KKR & Co. Inc. | NYSE |
| SHW | `0000089800` | SHERWIN WILLIAMS CO | NYSE |
| ECL | `0000031462` | ECOLAB INC. | NYSE |
| SPG | `0001063761` | SIMON PROPERTY GROUP INC. | NYSE |
| CEG | `0001868275` | Constellation Energy Corp | Nasdaq |
| AMT | `0001053507` | AMERICAN TOWER CORP /MA/ | NYSE |
| MCO | `0001059556` | MOODYS CORP /DE/ | NYSE |
| MDLZ | `0001103982` | Mondelez International, Inc. | Nasdaq |
| ELV | `0001156039` | Elevance Health, Inc. | NYSE |
| ITW | `0000049826` | ILLINOIS TOOL WORKS INC | NYSE |
| HLT | `0001585689` | Hilton Worldwide Holdings Inc. | Nasdaq |
| CDNS | `0000813672` | CADENCE DESIGN SYSTEMS INC | Nasdaq |
| TGT | `0000027419` | TARGET CORP | NYSE |
| EPD | `0001061219` | ENTERPRISE PRODUCTS PARTNERS L.P. | NYSE |
| CVNA | `0001690820` | CARVANA CO. | NYSE |
| CL | `0000021665` | COLGATE PALMOLIVE CO | NYSE |
| EOG | `0000821189` | EOG RESOURCES INC | NYSE |
| RSG | `0001060391` | REPUBLIC SERVICES, INC. | NYSE |
| NSC | `0000702165` | NORFOLK SOUTHERN CORP | NYSE |
| INTU | `0000896878` | INTUIT INC. | Nasdaq |
| DASH | `0001792789` | DoorDash, Inc. | Nasdaq |
| AJG | `0000354190` | Arthur J. Gallagher & Co. | NYSE |
| ORLY | `0000898173` | O REILLY AUTOMOTIVE INC | Nasdaq |
| VRT | `0001674101` | Vertiv Holdings Co | NYSE |
| KMI | `0001506307` | KINDER MORGAN, INC. | NYSE |
| APO | `0001858681` | Apollo Global Management, Inc. | NYSE |
| CI | `0001739940` | Cigna Group | NYSE |
| SLB | `0000087347` | SLB LIMITED/NV | NYSE |
| APD | `0000002969` | Air Products & Chemicals, Inc. | NYSE |
| AEP | `0000004904` | AMERICAN ELECTRIC POWER CO INC | Nasdaq |
| URI | `0001067701` | UNITED RENTALS, INC. | NYSE |
| GWW | `0000277135` | W.W. GRAINGER, INC. | NYSE |
| KMB | `0000055785` | KIMBERLY CLARK CORP | Nasdaq |
| COR | `0001140859` | Cencora, Inc. | NYSE |
| DDOG | `0001561550` | Datadog, Inc. | Nasdaq |
| TDG | `0001260221` | TransDigm Group INC | NYSE |
| ALL | `0000899051` | ALLSTATE CORP | NYSE |
| ET | `0001276187` | Energy Transfer LP | TXSE |
| ROST | `0000745732` | ROSS STORES, INC. | Nasdaq |
| LNG | `0000003570` | Cheniere Energy, Inc. | NYSE |
| BSX | `0000885725` | BOSTON SCIENTIFIC CORP | NYSE |
| TRGP | `0001389170` | Targa Resources Corp. | NYSE |
| DLR | `0001297996` | DIGITAL REALTY TRUST, INC. | NYSE |
| MPWR | `0001280452` | MONOLITHIC POWER SYSTEMS, INC. | Nasdaq |
| PSA | `0001393311` | Public Storage | NYSE |
| HOOD | `0001783879` | Robinhood Markets, Inc. | Nasdaq |
| BE | `0001664703` | Bloom Energy Corp | NYSE |
| MET | `0001099219` | METLIFE INC | NYSE |
| EW | `0001099800` | Edwards Lifesciences Corp | NYSE |

The additive loader inserted all 156 new companies and skipped the 92 existing
records with no differences. Independent strong base-table verification at
`2026-12-05T00:41:45.939Z` matched all 248 enabled records exactly to the seed,
with no missing, extra or mismatched rows. The enabled-company index independently
returned all 248 CIKs. Evidence is retained outside Git at
`/private/tmp/finbot-universe-20261204-production-verification.json`.

The normal five-minute company reload picks up additions; new companies use hourly
safety polling until calendar expectations are available. Runtime pickup and fresh
248-company calendar coverage were not separately verified. No service restart or
release was performed. The daily Yahoo refresh schedule and fixed live acceptance
cutoff `2026-10-06T04:00:00Z` remain unchanged.
