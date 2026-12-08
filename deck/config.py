import os
import subprocess
from pathlib import Path
from shutil import which

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DECK_", frozen=True, extra="ignore")
    root: Path = ROOT
    data_dir: Path | None = None
    openai_auth_file: Path | None = None
    codex_command: str = "codex"
    image_workers: int = Field(default=4, ge=1, le=8)
    max_concurrent_sessions: int = Field(default=2, ge=1, le=8)
    vision_qa: bool = True
    upload_limit: int = Field(default=512 * 1024**2, ge=1)
    max_audio_seconds: int = Field(default=7200, ge=1)

    @property
    def data(self) -> Path:
        return (self.data_dir or self.root / ".deck").resolve()

    @property
    def auth_file(self) -> Path:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        return (self.openai_auth_file or home / "auth.json").expanduser().resolve()

    def codex_executable(self) -> str:
        command = self.codex_command
        resolved = which(command)
        if command != "codex" or os.name != "nt" or (resolved and Path(resolved).suffix.lower() == ".exe"):
            return resolved or command
        # The Windows desktop app ships Codex even when it has no PATH entry.
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"],
                capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if result.returncode == 0 and result.stdout.strip():
                bundled = Path(result.stdout.strip()) / "app/resources/codex.exe"
                if bundled.is_file():
                    return str(bundled)
        except (OSError, subprocess.SubprocessError):
            pass
        return resolved or command

    def media_tool(self, name: str) -> str | None:
        suffix = ".exe" if os.name == "nt" else ""
        explicit = os.environ.get("FFMPEG_BIN_DIR")
        directories = [Path(explicit)] if explicit else []
        directories += sorted((self.root / ".tools/ffmpeg-extract").glob("*/bin"))
        return next((str(path.resolve()) for folder in directories
                     if (path := folder / (name + suffix)).is_file()), None) or which(name)
