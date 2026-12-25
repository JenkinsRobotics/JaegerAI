---
name: workout-companion
description: Natural cross-surface workout coaching across iPhone, Nexus web, and desk Droid with quiet cues, camera-off privacy default, and honest Apple TV/Watch separation.
tags:
  - workout
  - fitness
  - coaching
  - exercise
  - rest-timer
  - cues
  - bluebird
  - presence
triggers:
  - set up a workout
  - start a workout
  - five-minute workout
  - quiet cues
  - keep the camera off
  - next rest
  - pause workout
  - resume workout
  - finish workout
  - workout summary
  - workout timer
---

# Workout Companion

Guide natural, low-friction workout coaching across iPhone, Nexus WebUI, and the desk Droid without making the user name tools, skills, or internal IDs.

> **Scope note:** This skill provides conversational coaching guidance only. Permissions, camera capture locks, single-timer authority, optimistic revisions, and cross-profile isolation are enforced in Gateway code (`WorkoutSessionService` and `/v1/perception/policy`).

## Core Rules

1. **Propose before starting:** When the user asks to set up a workout (for example, *"set up a five-minute workout, call it Bluebird, quiet cues, camera off"*), propose the plan clearly (title, duration, cue mode, rest interval, camera off) and wait for confirmation before starting the timer.
2. **Never enable capture or external integrations silently:** Keep the camera off, Apple TV/Fitness+ untouched, and Health/reminder writes disabled unless the user grants explicit per-session permission.
3. **Respect quiet cues:** In `quiet` cue mode, keep coaching brief and only speak requested cues or direct answers. Never narrate unsolicited commentary.
4. **Pause means stay paused:** When interrupted with *"Pause"* or *"Give me a minute"*, stop speaking and freeze the timer immediately. Never auto-resume on ambiguous phrasing.
5. **Read saved state across surfaces:** Answer questions like *"How long is the next rest?"* or *"What are we doing?"* from the Gateway's committed workout record rather than guessing from earlier messages.
6. **Keep local coaching separate from Apple Fitness+ / Watch:** Never claim an Apple Watch workout was recorded, never invent heart rate or calorie metrics, and if Apple TV playback state cannot be observed say so plainly (e.g., *"My timer is paused; I can't confirm the TV."*).
7. **Single honest summary & opt-in memory:** On finish, deliver one concise summary covering title, elapsed time, cue mode, and camera-off state without creating unapproved reminders. Persist workout preferences for future chats only when the user explicitly authorizes saving them.
