from jarvis_hub.jarvis_voice import VoiceSession, State

def test_hundred_turns():
    voice = VoiceSession()
    for _ in range(100):
        token = voice.wake()
        assert voice.transcript(token, "hello")
        assert voice.speak(token)
        assert voice.wake() is None
        assert not voice.transcript(token, "speaker feedback")
        assert voice.finish(token)
        assert voice.state == State.IDLE

def test_stop_invalidates_callbacks():
    voice = VoiceSession()
    old = voice.wake()
    voice.transcript(old, "hello")
    voice.stop()
    new = voice.wake()
    assert not voice.speak(old)
    assert not voice.finish(old)
    assert voice.transcript(new, "new request")

def test_mute():
    voice = VoiceSession()
    voice.stop(mute=True)
    voice.stop()
    assert voice.wake() is None
    voice.unmute()
    assert voice.wake() is not None

def test_empty_transcript():
    voice = VoiceSession()
    assert not voice.transcript(voice.wake(), " ")
    assert voice.state == State.IDLE
