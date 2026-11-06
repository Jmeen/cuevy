"""Ephemeral tokens for the browser's own Gemini Live connection (02 4.5). The browser sends
audio straight to Google; the server never receives sound. The token is locked to the
transcription model, the meeting language and manual activity detection."""

import asyncio
import datetime

from server import llm, settings


def live_config(language):
    return {
        "response_modalities": ["TEXT"],
        "input_audio_transcription": {"language_codes": [settings.LANGUAGE_CODES[language]]},
        "realtime_input_config": {"automatic_activity_detection": {"disabled": True}},
    }


async def issue(language):
    now = datetime.datetime.now(tz=datetime.timezone.utc)
    expires = now + datetime.timedelta(minutes=settings.TOKEN_MINUTES)
    config = {
        "uses": 1,
        "expire_time": expires,
        "new_session_expire_time": expires,
        "live_connect_constraints": {"model": settings.LIVE_MODEL, "config": live_config(language)},
    }
    token = await asyncio.to_thread(llm.live_token, config)
    return {"token": token, "model": settings.LIVE_MODEL, "sample_rate": settings.LIVE_SAMPLE_RATE,
            "config": live_config(language), "expires_in": settings.TOKEN_MINUTES * 60}
