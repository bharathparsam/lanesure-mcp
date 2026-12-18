from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    chroma_path: Path | None = None
    chroma_host: str | None = None
    chroma_port: int = 8001
    chroma_ssl: bool = False
    collection: str = "lanesure"
    rules_file: Path = Path(__file__).resolve().parents[1] / "rules" / "claims.json"

    @classmethod
    def from_env(cls):
        root = Path(__file__).resolve().parents[2]
        return cls(
            data_dir=Path(os.environ.get("DATA_DIR", root / "data")).resolve(),
            chroma_path=Path(os.environ["CHROMA_DATA_DIR"]).resolve()
            if os.environ.get("CHROMA_DATA_DIR") else None,
            chroma_host=os.environ.get("CHROMA_HOST"),
            chroma_port=int(os.environ.get("CHROMA_PORT", "8001")),
            chroma_ssl=os.environ.get("CHROMA_SSL", "false").lower() == "true",
            collection=os.environ.get("LANESURE_CHROMA_COLLECTION", "lanesure"),
            rules_file=Path(os.environ.get("LANESURE_RULES_FILE", cls.rules_file)).resolve(),
        )
