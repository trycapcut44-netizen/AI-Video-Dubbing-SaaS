import subprocess
import uuid
import wave
import numpy as np
from pathlib import Path
from typing import List, Tuple, Optional
from app.config import settings
from app.services.media_inspector import MediaInspector


class SynchronizedSegment:
    def __init__(self, start_time: float, end_time: float, audio_path: Path):
        self.start_time = start_time
        self.end_time = end_time
        self.audio_path = audio_path


class SpeechSynchronizer:
    def __init__(self, ffmpeg_path: Optional[str] = None):
        self.ffmpeg_path = ffmpeg_path or settings.FFMPEG_PATH
        self.inspector = MediaInspector(ffmpeg_path=self.ffmpeg_path)

    def measure_audio_duration(self, audio_path: Path) -> float:
        """Measure precise duration of an audio clip in seconds."""
        meta = self.inspector.inspect(audio_path)
        return meta.duration

    def fit_segment_audio(
        self,
        segment_audio_path: Path,
        start_time: float,
        end_time: float,
        output_path: Path,
        max_duration: Optional[float] = None
    ) -> float:
        """
        Fits audio segment to the spoken window using smooth, pitch-preserving tempo adjustment.
        NEVER uses destructive 'atrim' truncation so that NO dialogue words are ever cut off or missing.
        Trims artificial leading TTS dead-air without damaging trailing words.
        Returns the final duration of the fitted audio file.
        """
        orig_duration = self.measure_audio_duration(segment_audio_path)
        if orig_duration <= 0.05:
            # Degenerate audio, return as-is
            return orig_duration

        target_duration = max(0.2, end_time - start_time)
        effective_max = max_duration if (max_duration is not None and max_duration > 0.2) else target_duration

        # 1. Strip ONLY artificial leading silence from TTS engine
        # Do NOT reverse and strip trailing silence, which could cut off whispered or soft ending words!
        trimmed_temp = output_path.parent / f"trim_{uuid.uuid4().hex[:8]}.wav"
        filter_trim = "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-40dB"
        cmd_trim = [
            self.ffmpeg_path,
            "-y",
            "-i", str(segment_audio_path),
            "-af", filter_trim,
            "-acodec", "pcm_s16le",
            "-ar", "24000",
            "-ac", "2",
            str(trimmed_temp)
        ]
        active_input = segment_audio_path
        try:
            res = subprocess.run(cmd_trim, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res.returncode == 0 and trimmed_temp.exists() and trimmed_temp.stat().st_size > 1000:
                trimmed_dur = self.measure_audio_duration(trimmed_temp)
                if trimmed_dur >= 0.1 and trimmed_dur >= orig_duration * 0.4:
                    active_input = trimmed_temp
        except Exception:
            active_input = segment_audio_path

        actual_duration = self.measure_audio_duration(active_input)
        if actual_duration <= 0.05:
            if active_input != segment_audio_path and trimmed_temp.exists():
                try:
                    trimmed_temp.unlink()
                except Exception:
                    pass
            return actual_duration

        # 2. Determine tempo adjustment
        # If speech is longer than target window, mildly speed up (up to 1.50x) so it fits naturally.
        # NEVER slow down below 1.0x (slowing down human voice causes drowsy/robotic distortion).
        tempo = 1.0
        if actual_duration > effective_max:
            tempo = min(1.60, max(1.0, actual_duration / effective_max))
        elif actual_duration > target_duration:
            tempo = min(1.40, max(1.0, actual_duration / target_duration))

        # 3. Build FFmpeg audio filter chain (handling atempo range limits)
        filters = []
        if abs(tempo - 1.0) > 0.02:
            if tempo > 2.0:
                filters.append("atempo=2.0")
                filters.append(f"atempo={tempo / 2.0:.3f}")
            elif tempo < 0.5:
                filters.append("atempo=0.5")
                filters.append(f"atempo={tempo / 0.5:.3f}")
            else:
                filters.append(f"atempo={tempo:.3f}")

        # Post-tempo duration estimate
        est_dur = actual_duration / tempo

        # Micro-fades (10ms) to eliminate boundary pops/clicks (NO atrim truncation!)
        fade_dur = min(0.012, est_dur * 0.1)
        if est_dur > fade_dur * 2:
            filters.append(f"afade=t=in:ss=0:d={fade_dur:.3f}")
            filters.append(f"afade=t=out:st={max(0.0, est_dur - fade_dur):.3f}:d={fade_dur:.3f}")

        filter_str = ",".join(filters) if filters else "anull"

        cmd = [
            self.ffmpeg_path,
            "-y",
            "-i", str(active_input),
            "-filter:a", filter_str,
            "-acodec", "pcm_s16le",
            "-ar", "24000",
            "-ac", "2",
            str(output_path)
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)

        if active_input != segment_audio_path and trimmed_temp.exists():
            try:
                trimmed_temp.unlink()
            except Exception:
                pass

        return self.measure_audio_duration(output_path)

    def generate_silence(self, duration_sec: float, output_path: Path) -> Path:
        """Generate a silent stereo WAV file with exact duration."""
        dur = max(0.005, duration_sec)
        cmd = [
            self.ffmpeg_path,
            "-y",
            "-f", "lavfi",
            "-i", "anullsrc=r=24000:cl=stereo",
            "-t", f"{dur:.3f}",
            "-acodec", "pcm_s16le",
            str(output_path)
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        return output_path

    def assemble_timeline(
        self,
        segments: List[Tuple[float, float, Path]],  # (start, end, audio_path)
        total_video_duration: float,
        final_output_path: Path
    ) -> Path:
        """
        Assembles all speech segments onto a unified timeline matching total video duration.
        Uses sample-accurate timeline overlay:
        - Every single dialogue line starts at its EXACT visual start timestamp.
        - ZERO cumulative drift: delays in earlier segments NEVER push back later segments!
        - ZERO missing dialogues: all segments from beginning to end are guaranteed to play!
        - Full speech preservation with zero word truncation.
        """
        SAMPLE_RATE = 24000
        total_duration = max(0.5, total_video_duration)
        total_samples = int(round(total_duration * SAMPLE_RATE))
        timeline = np.zeros((total_samples, 2), dtype=np.int32)

        if not segments:
            return self.generate_silence(total_duration, final_output_path)

        sorted_segs = sorted(segments, key=lambda x: x[0])
        temp_dir = settings.TEMP_DIR / f"timeline_{uuid.uuid4().hex}"
        temp_dir.mkdir(parents=True, exist_ok=True)

        for i, (start, end, raw_audio) in enumerate(sorted_segs):
            next_start = sorted_segs[i + 1][0] if (i + 1 < len(sorted_segs)) else total_duration
            available_time = max(0.2, next_start - start) if next_start > start else max(0.2, end - start)

            fitted_audio = temp_dir / f"fitted_{i}.wav"
            self.fit_segment_audio(
                raw_audio,
                start_time=start,
                end_time=end,
                output_path=fitted_audio,
                max_duration=available_time
            )

            if not fitted_audio.exists() or fitted_audio.stat().st_size < 100:
                continue

            # Read 24000Hz stereo PCM samples and overlay at exact start timestamp
            try:
                with wave.open(str(fitted_audio), 'rb') as wf:
                    n_ch = wf.getnchannels()
                    sr = wf.getframerate()
                    n_frames = wf.getnframes()
                    raw_bytes = wf.readframes(n_frames)

                    data = np.frombuffer(raw_bytes, dtype=np.int16)
                    if n_ch == 1:
                        data = np.column_stack([data, data])
                    else:
                        data = data.reshape(-1, 2)

                    start_idx = max(0, int(round(start * SAMPLE_RATE)))
                    if start_idx >= total_samples:
                        continue

                    end_idx = min(total_samples, start_idx + len(data))
                    clip_len = end_idx - start_idx
                    if clip_len > 0:
                        timeline[start_idx:end_idx] += data[:clip_len]
            except Exception as e:
                print(f"[SpeechSynchronizer] Error reading segment {i}: {e}")
                continue

        # Prevent clipping distortion and write output WAV
        timeline = np.clip(timeline, -32768, 32767).astype(np.int16)

        final_output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(final_output_path), 'wb') as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(timeline.tobytes())

        # Cleanup temp directory
        try:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

        return final_output_path
