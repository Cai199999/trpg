from app.application.narration_guard import NarrationGuard


def test_public_narration_normalizes_singular_you() -> None:
    guard = NarrationGuard()
    result = guard.inspect("你推开门。你们听见钟声。你的手在抖。", {})
    assert "你推开门" not in result.text
    assert "你们推开门" in result.text
    assert "你们听见钟声" in result.text
    assert "你们的手在抖" in result.text


def test_public_narration_keeps_private_terms_masked() -> None:
    guard = NarrationGuard()
    result = guard.inspect("你把秘密说出口。", {}, private_terms=["你把秘密说出口。"])
    assert "你把秘密说出口" not in result.text
    assert "……" not in result.text
    assert "character_secret_line" in result.issues
