import asyncio
import base64
from pathlib import Path

from services.stt_tts import synthesize_speech


ASSETS = {
    "filler_tadka.mp3": "Ek minute beta, let the tadka splutter properly...",
    "noisy_cooker.mp3": (
        "The pressure cooker is loud today beta, tell me that ingredient once more."
    ),
}
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "frontend" / "public" / "audio"


async def generate_assets() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, text in ASSETS.items():
        encoded_audio = await synthesize_speech(text)
        (OUTPUT_DIR / filename).write_bytes(base64.b64decode(encoded_audio))
        print(f"Generated frontend/public/audio/{filename}")


if __name__ == "__main__":
    asyncio.run(generate_assets())
