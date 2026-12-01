# Fixture sources

Phone-style test audio: 8 kHz, mono, mu-law, in a WAV container. This is what Twilio Media Streams
sends and what the router forwards to Velma unchanged.

| File | What it is | Source |
| - | - | - |
| `synthetic-1-8k-mulaw.wav` | Synthetic voice, about 9 s | Piper TTS, voice `en_US-ljspeech-medium`. Voice trained on LJ Speech, public domain. Taken from `modulate-ai/velma-skills` fixtures |
| `real-1-8k-mulaw.wav` | Human speech, 12 s | LibriVox, "Aesop's Fables, Volume 2", "The Fox and The Stork". Public domain. From `modulate-ai/velma-skills` fixtures |
| `real-2-8k-mulaw.wav` | Human speech, 12 s | LibriVox, "Aesop's Fables, Volume 1", "The North Wind and The Sun". Public domain. From `modulate-ai/velma-skills` fixtures |

Made with:

    ffmpeg -i real-1.wav -ac 1 -ar 8000 -c:a pcm_mulaw real-1-8k-mulaw.wav

These are studio-style recordings squeezed into a phone codec. They exercise the pipeline.
They are not a measure of accuracy on real phone calls. Do not tune thresholds on them.
