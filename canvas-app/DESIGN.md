# Design

Canvas App follows Apple's own app language (binding brand commitment: "like an official Apple app"). Craft bar: Reminders, Voice Memos, Calendar.

## Colors
- Semantic system colours only (label, secondaryLabel, systemBackground, separator), so Dark Mode and Increase Contrast come free. No hex in Swift.
- **Tint:** one accent drives every interactive element (system blue by default; see Themes).
- **Lists and courses:** a stable system colour from the name (`ListStyle.color`): Inbox gray, Health pink, People orange, Errands green, Home brown, Work indigo, Money mint, anything else hashed into blue, red, orange, green, purple, pink, teal, indigo, brown, mint, cyan, yellow. Same colour in Tasks, School, Study Plan and Focus.
- **Meaning colours:** red for overdue, missing and recording; orange for the tasks ring, streak and High priority; cyan for focus time (`RingStyle`); green for completed changes. These never follow the accent.

## Typography
- SF Pro through system text styles only: Large Title for tab roots, Body for rows, Subheadline and Caption for metadata, Headline for bar titles. Dynamic Type everywhere; at accessibility sizes secondary captions drop before primary content truncates.
- Monospaced (tabular) digits for times, grades, counts and percentages.
- SF Rounded for numbers that are the content: grades, ring counts, the Focus clock (light weight, scaled with `@ScaledMetric`).

## Components
- **Structure:** five-tab `TabView` (Talk, Tasks, School, Sources, Settings) with iOS 26 Liquid Glass, sidebar on iPad. The Mac uses a Mail-style `NavigationSplitView`: an always-open sidebar (sections, Tasks badge, today's rings and streak at the foot), grouped forms like System Settings, Talk as a centred conversation with a Messages-style composer, and a Talk button in the toolbar. The talk control lives in `tabViewBottomAccessory`, so voice capture is one tap away on every tab. Inset grouped lists; sheets for focused edits.
- **Icons:** SF Symbols. Settings-style tinted squares (`TintedIcon`) for settings and sources rows, filled circles (`ListIcon`) for lists and courses.
- **Task row:** circle toggle (44 pt hit area), title with `!!!` for High priority, notes, one metadata line (due, list, link, repeat, merges). Swipe right: Tomorrow, Next Week, Focus. Swipe left: Delete, Flag.
- **Filter chips:** capsules with icon, name and count; selected fills with the filter's colour.
- **Rings:** Fitness-style, tasks outside, focus inside (`Rings`).
- **Buttons:** system styles only: `.borderedProminent` for the one primary action, `.bordered` for secondary, `.glass` for floating circular controls.

## Signature moments
- **Recording accessory:** mic → live timer, last words, stop, all in the tab-bar accessory.
- **Change card:** every AI update is a card of changes (added, merged ×N, completed…) with one Undo.
- **What was sent:** a ledger sheet that shows exactly what left the phone, tokens and all.
- **Focus:** one task, one cyan countdown ring (the focus-ring colour), light rounded digits, End Session and Complete Task. Shown over every tab like a full-screen cover; chevron or pull down minimizes it to the talk bar, which keeps counting down. Overtime shows "+m:ss" and asks how much to log.
- **Tick:** the circle fills in the list colour with a bounce and the title strikes through; the row leaves 0.8 s later unless tapped again.

## Habit loop
Apple Fitness, not a game. Progress is derived from real work (finished tasks, logged study time), never bought or lost to penalties.
- **Rings:** tasks (orange, outer) and focus minutes (cyan, inner). Fixed colours under every theme so they keep their meaning. Daily goals live in the Progress sheet.
- **Streak:** flame plus day count, grey until today's day is done. Freezes (snowflake) are earned, one per 7 days, up to 2; a missed day uses one automatically.
- **Awards:** 10 SVG medallions pair a centered mark with a soft tinted disc. Each row is centered, including the last row when it has fewer awards. Locked awards are desaturated and show a progress bar. Apple apps and the web app use the same artwork. Apple apps fall back to SF Symbols when artwork is missing.
- **Celebrations:** a small toast for the first thing done each day, a full-screen moment (confetti once, success haptic) for closed rings or a new award. Nothing celebrates on launch or when a goal is lowered. Reduce Motion drops the confetti.
- **No guilt:** one optional reminder at 8 PM, only on a day with nothing done. No hearts, no leaderboards, no sad mascots.

## Themes
- Accent (blue default, indigo, purple, pink, red, orange, green, teal, graphite) sets the app tint and the window tint (UIKit menus). Lists and courses keep their own colours.
- Mode: System, Light or Dark.

## Web app
- Same system colours, with darker or lighter variants for text and filled controls (`--link`, `--late`, `--solid`) so everything reads at 4.5:1 or better.
- Sidebar of views and lists, one reading column, details on the right (full screen on phones). Icons are inline SVG outlines in `Icon.svelte`.
- Today answers "what is due and what is next": overdue, today, tomorrow, next 7 days.
- Undo instead of a question where possible; one dialog (`Ask.svelte`) for the rest.

## Rules
- Native controls only: no custom navigation, toggles or pickers.
- No decoration chrome: no gradients on surfaces, glass only where the system draws it.
- Every interactive element is at least 44×44 pt and has a VoiceOver label.
