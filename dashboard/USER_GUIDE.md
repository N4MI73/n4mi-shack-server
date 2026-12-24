# Propagation Dashboard: user guide

Open `http://<server>:8073/` on any device at home. It is made to stay open on
a shack screen, and updates itself.

## A quick look before you operate

1. **Any banner at the top?** Deal with that first. One kind is about the
   weather and your tower, the other about solar flares.
2. **Read the band cards.** Start with the green ones.
3. **Look at the K-index.** At 5 or more, expect trouble, above all on paths
   near the poles.
4. **Check the DXpeditions box** for stations worth hunting today.

The ratings are a guide, not a verdict. Check the bands anyway: the ionosphere
does unexpected things sometimes.

## Band ratings

| Rating | What you should hear |
|---|---|
| **GOOD** | DX on SSB |
| **FAIR** | DX on FT8 only, or North America only on SSB |
| **POOR** | North America only, or nothing, even on FT8 |

- There is one rating for each band, not one for each mode. Under FAIR, it is
  worth trying FT8 even when SSB sounds quiet.
- Each card shows the time of day used for that band: Night, Dawn, Day or Dusk.
  It follows the real sunrise and sunset at the home grid. 80m switches at
  sunset and sunrise. 160m waits until it is properly dark.
- For 12 hours after a geomagnetic storm the ratings are held down. A "Storm
  recovery" line says so, with the time it ends.

## The numbers across the top

| Tile | Green | Amber | Red |
|---|---|---|---|
| **K-INDEX** | up to 2 | above 2, up to 4 | above 4 |
| **A-INDEX** | up to 7 | 8 to 29 | 30 or more |
| **SOLAR WIND** (km/s) | below 400 | 400 to 499 | 500 or more |
| **BZ** (nT) | 0 or above | down to -10 | -10 or lower |
| **X-RAY** | A or B class | M class | X class |

- **C-class** X-rays are shown in the page's own accent color. They are common
  and rarely matter.
- **SFI** is the solar flux. Higher usually helps the higher bands. **SSN** is
  the sunspot number.
- **BZ** below zero lets the solar wind disturb the Earth's magnetic field. It
  is an early hint, and doesn't change the ratings.
- **CONDITIONS** is a one-word summary of solar flux and K-index only. When it
  and a band card differ, go by the band card.

## Storm and tower alerts

The weather comes from the home Tempest weather station and the National
Weather Service. The highest level wins.

| Level | Raised by |
|---|---|
| **CAUTION** | Lightning within 80 km (50 miles), gusts of about 35 mph, or an NWS wind advisory, dense fog advisory, thunderstorm notice or special weather statement |
| **WARNING** | Lightning within 40 km (25 miles), or an NWS severe thunderstorm or tornado watch, high wind warning, flash flood watch or warning |
| **CRITICAL** | An NWS severe thunderstorm warning, tornado warning or emergency, extreme wind warning, or flash flood emergency |

Lightning counts for 30 minutes after the last strike.

**X DISMISS** hides the banner on this screen. It comes back when the level
changes. The STORM STATUS tile always shows the current level.

> **This is a helper, not a safety system.** It depends on the internet, on
> PropMon and on this page being open, and it makes no sound. Keep a NOAA
> Weather Radio for warnings. If you hear thunder, don't touch the tower.

## Radio blackout alerts

A strong solar flare can wipe out HF on the sunlit side of the Earth within
minutes, the lower bands first.

| Level | X-ray class | NOAA scale |
|---|---|---|
| **CAUTION** | M1 to M4.9 | R1, minor |
| **WARNING** | M5 to M9.9 | R2, moderate |
| **CRITICAL** | X1 or more | R3 or higher, strong |

A blackout usually fades within an hour or two. Try the higher bands first.
Both kinds of banner can show at the same time, and each is dismissed on its
own.

## NOAA space weather scales

**R** is radio blackouts, **S** is solar radiation storms and **G** is
geomagnetic storms, each from 0 (quiet) to 5 (extreme). You get the value now,
the highest in the last 24 hours, and a three-day forecast. In the forecast, the
percentages are the chance of a blackout (R1-2, or R3 and up) and of a
radiation storm (S1 and up).

## DXpeditions, map and links

- **DX EXPEDITIONS · ACTIVE** lists those on the air now, with the end date. The
  date turns amber when it ends today or tomorrow.
- **The map** shows the maximum usable frequency (MUF) from KC2G. Click it to
  open it full size.
- **The buttons above the map** open other propagation views and DX clusters.
  **Quick Links** holds HamAlert, DXpedition lists, VOACAP, LoTW, Club Log and
  more. Everything opens in a new tab.

## How fresh is it?

Ratings and solar data refresh every 5 minutes, and storm status every minute.
**REFRESH** fetches the ratings and DXpeditions at once. The three HamQSL
pictures load with the page, so reload the page to update those.

| What you see | What it means |
|---|---|
| **STALE** with a number of minutes | The data is more than 15 minutes old. The cards are greyed |
| **PROPMON OFFLINE** | The rating engine isn't answering. You see the last ratings, greyed, with their age |
| **RATINGS UNAVAILABLE** | There is no usable solar data right now. Not the same as poor bands |

If one of these stays for more than half an hour, see
[Troubleshooting](README.md#troubleshooting).
