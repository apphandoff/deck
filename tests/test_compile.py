from deck.models import FrameSpec
from deck.pipeline.audio import probe
from deck.pipeline.compile import compile_video
from deck.store import file_hash

from conftest import recording


async def test_ffmpeg_mixed_transitions_frame_count(setup_project, monkeypatch):
    monkeypatch.setattr("deck.pipeline.compile.BATCH", 3)
    folder = setup_project.root
    (folder / "frames").mkdir()
    (folder / "audio.wav").write_bytes(recording(3))
    from conftest import png
    rows, hashes = [], {}
    for idx, effect in enumerate(("dark_dip", "feathered_reveal", "dissolve", "camera_push", "cut"), 1):
        path = folder / f"frames/{idx:03}.png"
        path.write_bytes(png((30 * idx, 40, 60), (1536, 864)))
        hashes[idx] = file_hash(path)
        rows.append(FrameSpec(index=idx, start=(idx-1)*.6, end=idx*.6, spoken_text="", scene_beat="A scene",
                              image_prompt="A scene", entity_ids=[], transition=effect))
    result = await compile_video(setup_project, folder, {"duration": 3, "audio_file": "audio.wav"},
                                 rows, hashes, lambda _: None)
    assert result["sha256"] == file_hash(folder / "video.mp4")
    info = await probe(setup_project, folder / "video.mp4")
    video = next(row for row in info["streams"] if row["codec_type"] == "video")
    assert int(video["nb_frames"]) == 90
