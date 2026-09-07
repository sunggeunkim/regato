# ADR 0010 - caption language is chosen per job

## Status

Accepted.

## Context

Burned-in captions always followed the job transcript.
Whisper auto-detects the spoken language, and karaoke is burned from those words.
There was no way, at job creation, to put English on a Korean video or Korean on an English one.

Hinting Whisper with the caption language was the obvious alternative.
Forcing `language="en"` on a Korean video produces phonetic garbage, not English subtitles, and would reopen stored-transcript identity: two language hints of the same video cannot share one `(source_key, model_size, scope)` entry.

A later Translate Transcript panel already existed, but it copied the original words onto translated segments, so karaoke would still have shown the spoken language.

## Decision

**Caption language is a rendering choice recorded on the job.**

`JobRecord.caption_language` holds an ISO 639-1 code from a catalogue in `caption_language.py`.
Every new job writes a real code; an empty column means "made before the choice existed" and captions from the transcript.

The job transcript stays spoken-language Whisper output.
Analysis, corrections and the stored transcript are untouched.
When any spoken segment is not already in the chosen language, the translator produces a caption transcript with its own timed words — original word counts do not survive translation — and `clip_renderer` burns that.
Whisper's `transcript.language` is not this question: it is one label for the whole video, and mixed Korean/English material still comes back tagged `ko`.

Whisper keeps `language=None`.
A spoken-language control is a follow-up if auto-detect keeps being wrong; `force_transcribe` is already the escape hatch for a bad transcript.

## Consequences

- The existing `transcript_{lang}.json` storage key is what a translated caption transcript is filed under.
- A clip's own edited transcript still wins: those are words the user put on that clip.
- TranslationPanel is left alone. It is a later, any-language action on the job page, not the burn-in path.
- Karaoke timings on a translation are redistributed across the original segment span, proportional to character length, because English and Korean do not have the same word count.
