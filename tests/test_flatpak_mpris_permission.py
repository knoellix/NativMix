from pathlib import Path


def test_flatpak_manifest_allows_mpris() -> None:
    text = Path("flatpak/net.knoellix.NativMix.yml").read_text(encoding="utf-8")
    assert "--talk-name=org.mpris.MediaPlayer2.*" in text
    assert "--socket=session-bus" not in text
