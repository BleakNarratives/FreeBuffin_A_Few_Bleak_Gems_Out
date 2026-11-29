# ART DIRECTION — Damian

**The look is a data contract, not a mood.** `timeline_planner.py` already emits
`segments[].visual` and `splice_slots[].visual_state`. This document says what
those words mean in pixels, so `clip_renderer.py` can be written against numbers
instead of taste, and two runs of the same timeline look identical.

If a value is not defined here, the renderer must not invent one. Add it here
first, then implement it.

---

## 1. Thesis

Two sources, one grid.

- **Amber (signal)** — what the machine measured: energy, tempo, the bar grid.
- **Cyan (body)** — what a human recorded: the take in `splices/`, its breath,
  its timing error, its grain.
- **White (the splice)** — the cut point. Never a soft dissolve. A seam you can
  point at, because it is a bar line.

Nothing is "beautified." Contrast is high, saturation is crushed, black is
black. The frame should look like it was printed, cut, and taped — because that
is literally what the pipeline does.

---

## 2. Palette

| token | hex | role |
|---|---|---|
| `void` | `#07080A` | base black; never lifted above `#0E1013` |
| `signal` | `#F2A93B` | amber: waveform, energy, track-side accents |
| `body` | `#59D6E0` | cyan: human take, response-side, film sprockets |
| `splice` | `#F5F2EA` | seam, cut flash, lyric highlight |
| `oxide` | `#6E3B2A` | tape, shadow warmth, grade falloff |
| `steel` | `#8C9199` | rulers, annotation, technical overlay |

Two accents maximum per frame. Amber and cyan may coexist only in `response`
frames, split by the seam. A `call` frame is amber-dominant; a `response` frame
is cyan-dominant. Never fifty-fifty except at the exact cut.

---

## 3. Frame grammar

Derived from `splice_slots[].visual_state` and `layout`:

| state | layout | frame |
|---|---|---|
| `call` | — | full-bleed track. Human side is a dark edge, 6–10% of width, unlit. |
| `response` | `split-vertical` | seam on the centre bar line; human left or right per `turn`. |
| `response` | `split-horizontal` | seam along the lower-third line; human below. |
| `response` | `pip-corner` | human inset at 22% width, hard 2px `splice` border, no drop shadow. |
| `response` | `push-out` | track pushes left on the beat; human enters from frame right. |

The seam is 4 px of `splice` at 70% opacity plus a 1-frame white flash on the
cut. No feather, no blur, no crossfade — those belong to audio (`crossfade_ms`),
not to the picture.

---

## 4. `visual{}` → render mapping

Each field in `segments[].visual` is normalised 0–1 unless noted. Ranges are
deliberately conservative: the look should read as *treated*, not *broken*.

| field | value | render meaning |
|---|---|---|
| `grade` | `amber-oxide` \| `cyan-cell` \| `neutral-print` | colour balance preset; see §5 |
| `contrast` | 0–1 | `eq=contrast=1.0+0.55*v` |
| `saturation` | 0–1 | `eq=saturation=1.0-0.75*v` (1 = near-monochrome) |
| `grain` | 0–1 | `noise=alls=6+18*v:allf=t+u` |
| `vignette` | 0–1 | `vignette=angle=PI/(4.6-1.2*v)` |
| `motion` | 0–1 | drift + zoom rate; `0` = locked frame, `1` = 1.06× push over the segment |
| `cut_on_beat` | bool | cut at measured beats, not on a fixed timer |
| `cut_every_beats` | int | subdivision period when `cut_on_beat` |
| `lyric_style` | see §6 | overlay treatment, never baked into the plate |
| `overlay` | string | technical annotation layer; may be `null` |

Energy scaling: where a field is absent, derive it from `segments[].energy`
mapped through the document's 25th/75th percentile — the same midpoint rule the
section planner uses, so picture and structure move together.

---

## 5. Grade presets

| preset | lift | gamma | gain | note |
|---|---|---|---|---|
| `amber-oxide` | `#0B0906` | `1.02` | `#F2A93B` @ 12% | track / verse |
| `cyan-cell` | `#05090B` | `0.98` | `#59D6E0` @ 10% | human response |
| `neutral-print` | `#080808` | `1.00` | `#F5F2EA` @ 6% | intro, bridge, outro |

Black point stays at or below 8/255. If a grade raises it, the grade is wrong.

---

## 6. Typography

One display face, one mono. Both OFL, both bundled at build time — no network
fetch at render, ever.

| role | face | treatment |
|---|---|---|
| display | **Anton** | uppercase, `-2%` tracking, 1.02 line-height |
| technical | **JetBrains Mono** | 11–13 px, `+6%` tracking, `steel` at 55% |

`lyric_style`:

- `lower-third-scratch` — Anton, lower third, 4 px `splice` underline that
  reveals left-to-right across the line's own time window.
- `kinetic-stack` — one word per beat, stacked, alternating 2 px horizontal
  jitter. Deterministic jitter from `sha1(segment_id + word_index)`.
- `centered-bare` — Anton, centred, no underline, no motion. Used once per
  track at most; scarcity is what makes it land.

Long lines split across the line's own window, evenly, by word boundary. No
word-level timing exists yet (see ROADMAP); do not fake it with a spring.

---

## 7. The plates

Static JPEGs in `docs/assets/`. Editorial identity only — they are never
composited into the video, and they carry no baked text, numbers, or logos.

| file | use |
|---|---|
| `hero-bicameral.jpg` | repo cover, README hero (21:9) |
| `plate-two-voices.jpg` | thesis plate — signal vs body (16:9) |
| `plate-tape-splice.jpg` | increment 2 plate — the cut as cache key (16:9) |

Regenerating a plate must preserve the seam-at-centre composition and the
amber/cyan split. A plate that reads as one colour has lost the argument.

---

## 8. Non-negotiables

1. **No text in images.** Typography is the renderer's job; plates stay wordless.
2. **No network at render time.** Fonts and plates are files in the repo.
3. **Deterministic.** Jitter, drift, and grain seeds come from content hashes,
   never from clocks or `random()`.
4. **One source of truth.** Palette lives here; when `clip_renderer.py` lands it
   gets a `PALETTE` dict that transcribes this table and nothing more.
5. **The seam is sacred.** `call` and `response` are cut states, not blend
   states. If a transition can't be expressed on a bar line, it doesn't ship.
