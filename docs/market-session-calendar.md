# Mofid market-session calendar (Asia/Tehran)

Last reviewed: 2027-01-01. These are baseline sessions, not a substitute for the symbol's current market-supervisor notice, halt, auction call, or broker status. Exchange notices and the symbol's own notice always take precedence.

| Instrument class | Pre-open / order collection | Continuous trading | Normal trading days | Notes |
|---|---:|---:|---|---|
| TSE/IFB listed shares and rights, equity/mixed ETFs, equity-based IFB derivatives | 08:45–09:00 | 09:00–13:00 from 2026-12-29; previously 09:00–12:30 | Saturday–Wednesday | The Dec 29 extension is market-segment-specific; other IFB markets retain their own notices. |
| Selected first/second-market listed shares with TAL | — | Not a continuous session | Saturday–Wednesday | Separate closing auction: 12:45–13:00 before 2026-12-29; 13:15–13:30 from 2026-12-29. It is not continuous trading and is exposed by `market_state(..., closing_auction_eligible=True)` only when eligibility is confirmed for that exact symbol. |
| Fixed-income ETFs | 08:25–08:30 | 08:30–18:00 | Saturday–Wednesday | The extension to 18:00 is separate from equity-session hours. |
| Eligible property / real-estate / project / fund-of-funds ETFs | 08:45–09:00 | 09:00–18:00 | Saturday–Wednesday | Classification requires an eligible instrument type; do not apply to all ETFs. |
| Energy financial instruments (derivatives, standard parallel forwards, futures, capacity certificates, energy ETFs, energy savings and eligible commodity certificates) | 08:55–09:00 | 09:00–15:00 | Saturday–Wednesday, excluding holidays | 08:55 is pre-open, not continuous matching. |
| Energy physical markets (electricity, oil, gas and other energy carriers) | None in the published baseline | 09:00–15:00 | Saturday–Wednesday, excluding holidays | Actual supply/auction procedures may have instrument-specific start times. |
| Gold/silver ETFs, including AYAR | 11:45–12:00 | 12:00–18:00 | Saturday–Wednesday | Thursday is not an AYAR ETF session. |
| Gold/silver warehouse receipts/certificates | 11:45–12:00 | 12:00–18:00; Thursday 12:00–15:00 | Saturday–Thursday, excluding Friday | Thursday session is distinct from gold ETF trading. |
| Non-saffron agricultural warehouse receipts | 11:45–12:00 | 12:00–18:00; Thursday 11:45–15:00 (pre-open 11:30–11:45) | Saturday–Thursday, excluding Friday | Saffron remains instrument-specific. |

## Guardrails

- `OPEN` means continuous trading only. Pre-open and TAL are distinct states; neither is an `OPEN` window.
- Unknown instruments remain `INSTRUMENT_SPECIFIC`; no generic 09:00–15:00 or 09:00–18:00 hours are inferred.
- The 09:00–15:00 energy schedule comes from the published schedule effective 2026-04-19 (1405/01/30) and must be overridden by newer exchange notices or a symbol-level schedule.
- Physical commodity halls in the Iran Mercantile Exchange do not share one universal session; follow the offer/tender and relevant hall notice.
- This module is a read-only calendar; it does not place, cancel, amend, or approve orders.

## Source notices reviewed

- Farabourse Media, notice for the effective 2026-12-29 (1405/10/08) equity-session change and TAL timing: https://t.me/s/farabourse_media?q=%23%D9%85%D8%B9%D8%A7%D9%85%D9%84%D8%A7%D8%AA_%D9%BE%D8%A7%DB%8C%D8%A7%D9%86%DB%8C
- Sana report republished on 2026-12-29: https://taminmali.com/news/n-718/
- Tasnim, energy-market schedule effective 2026-04-19 (1405/01/30): https://www.tasnimnews.ir/fa/news/1405/01/29/3568141/
- Current broker schedule summary (updated 2026-12-31): https://idbr.ir/market-hours
- Tasnim report on extended-hours investment funds: https://www.tasnimnews.ir/fa/news/1405/07/03/3705567/
