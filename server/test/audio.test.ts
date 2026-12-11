import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { asWav, byVoice, formField, voicesOf } from "../src/router/audio.js";

test("the model of a transcription is read from the form, as OpenAI's clients send it", () => {
  const b = "----x1";
  const part = (head: string, value: string) => `--${b}\r\n${head}\r\n\r\n${value}\r\n`;
  const body = Buffer.concat([
    Buffer.from(part('Content-Disposition: form-data; name="language"', "da") + part('Content-Disposition: form-data; name="model"', "roest-v3")),
    Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n`),
    Buffer.from([0, 255, 13, 10, 13, 10, 1]),
    Buffer.from(`\r\n--${b}--\r\n`),
  ]);
  assert.equal(formField(body, `multipart/form-data; boundary=${b}`, "model"), "roest-v3");
  assert.equal(formField(body, `multipart/form-data; boundary="${b}"`, "language"), "da");
  assert.equal(formField(body, `multipart/form-data; boundary=${b}`, "file"), undefined);
  assert.equal(formField(body, `multipart/form-data; boundary=${b}`, "prompt"), undefined);
  assert.equal(formField(body, "application/json", "model"), undefined);
});

test("a voice asked for by name goes to the model that has it; models listing other voices are left out", () => {
  const piper = { id: "piper-da", caps: { speed: 10, voices: ["da_DK-talesyntese-medium"] } };
  const kokoro = { id: "bloom-kokoro-en", caps: { voices: ["af_heart"] } };
  const other = { id: "other", caps: {} };
  const route = [piper, kokoro, other];
  assert.deepEqual(byVoice(route, "af_heart").map((m) => m.id), ["bloom-kokoro-en", "other"]);
  assert.deepEqual(byVoice(route, "da_DK-talesyntese-medium").map((m) => m.id), ["piper-da", "other"]);
  // No voice, or one no model lists (OpenAI's "alloy"): the route's own order, unchanged
  assert.equal(byVoice(route, undefined), route);
  assert.equal(byVoice(route, "alloy"), route);
  assert.equal(byVoice(route, ""), route);
  assert.deepEqual(voicesOf(other), null);
  assert.deepEqual(voicesOf({ caps: { voices: ["a", 3] } as never }), ["a"]);
});

test("a webm upload becomes 16 kHz WAV for the speech models, the other fields kept; a WAV is left as it came", { skip: !["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].some((p) => existsSync(p)) }, async () => {
  const dir = mkdtempSync(join(tmpdir(), "mux-wav-"));
  const webm = join(dir, "a.webm");
  execFileSync(["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].find((p) => existsSync(p))!, ["-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libopus", webm]);
  const b = "----x2";
  const ct = `multipart/form-data; boundary=${b}`;
  const form = (file: Buffer, name: string, type: string) => Buffer.concat([
    Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="model"\r\n\r\nwhisper\r\n`),
    Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="${name}"\r\nContent-Type: ${type}\r\n\r\n`), file,
    Buffer.from(`\r\n--${b}\r\nContent-Disposition: form-data; name="language"\r\n\r\nda\r\n--${b}--\r\n`),
  ]);
  const out = await asWav(form(readFileSync(webm), "a.webm", "audio/webm"), ct);
  const text = out.toString("latin1");
  assert.match(text, /filename="audio\.wav"\r\nContent-Type: audio\/wav\r\n\r\nRIFF/);
  assert.equal(formField(out, ct, "model"), "whisper");
  assert.equal(formField(out, ct, "language"), "da");
  assert.ok(text.endsWith(`\r\n--${b}--\r\n`));
  const wav = form(Buffer.from("RIFF....WAVE"), "b.wav", "audio/wav");
  assert.equal(await asWav(wav, ct), wav);
});

test("an iPhone M4A (its index at the end) is passed on as it came, never turned into a silent WAV; a webm too short to hear stays as sent", { skip: !["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].some((p) => existsSync(p)) }, async () => {
  const ff = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].find((p) => existsSync(p))!;
  const dir = mkdtempSync(join(tmpdir(), "mux-m4a-"));
  const m4a = join(dir, "a.m4a");
  /* AAC in MP4 as AVAudioRecorder writes it: mdat first, moov at the end; the pipe read of this gave a 78-byte WAV. */
  execFileSync(ff, ["-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=3", "-c:a", "aac", "-ar", "44100", m4a]);
  const bytes = readFileSync(m4a);
  assert.ok(bytes.indexOf("moov") > bytes.indexOf("mdat"), "the index sits after the sound");
  const b = "----x3";
  const ct = `multipart/form-data; boundary=${b}`;
  const form = (file: Buffer, name: string, type: string) => Buffer.concat([
    Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="${name}"\r\nContent-Type: ${type}\r\n\r\n`), file,
    Buffer.from(`\r\n--${b}\r\nContent-Disposition: form-data; name="model"\r\n\r\nedda-duo\r\n--${b}--\r\n`),
  ]);
  const sent = form(bytes, "part-3.m4a", "audio/mp4");
  assert.equal(await asWav(sent, ct), sent);
  const tiny = join(dir, "b.webm");
  execFileSync(ff, ["-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=0.1", "-c:a", "libopus", tiny]);
  const short = form(readFileSync(tiny), "b.webm", "audio/webm");
  assert.equal(await asWav(short, ct), short);
});

test("the model is read after a large file part, as Record sends a 30-second WAV before its model", () => {
  const b = "----x4";
  const wav = Buffer.concat([Buffer.from("RIFF"), Buffer.alloc(960_000, 1)]);
  const body = Buffer.concat([
    Buffer.from(`--${b}\r\nContent-Disposition: form-data; name="file"; filename="part.wav"\r\nContent-Type: audio/wav\r\n\r\n`), wav,
    Buffer.from(`\r\n--${b}\r\nContent-Disposition: form-data; name="model"\r\n\r\nmac-studio/edda-duo\r\n--${b}\r\nContent-Disposition: form-data; name="language"\r\n\r\nda\r\n--${b}--\r\n`),
  ]);
  assert.equal(formField(body, `multipart/form-data; boundary=${b}`, "model"), "mac-studio/edda-duo");
  assert.equal(formField(body, `multipart/form-data; boundary=${b}`, "language"), "da");
});
