"""Regression tests for deterministic mathematical correctness.

Covers the confirmed verification bugs (wrong answers accepted, correct
large-integer answers rejected by float precision loss), the controlled
expression parser, and structured final-answer validation.
"""
from jarvis_hub import intelligence


def test_confirmed_bug_wrong_answers_are_rejected():
    # 2 + 2 = -4, 14.0 and "4 is wrong, the answer is 5" must all be rejected.
    assert intelligence.verify_answer("2 + 2", "-4")["ok"] is False
    assert "math_mismatch" in intelligence.verify_answer("2 + 2", "-4")["issues"]
    assert intelligence.verify_answer("2 + 2", "14.0")["ok"] is False
    assert intelligence.verify_answer("2 + 2", "4 is wrong, the answer is 5")["ok"] is False
    assert intelligence.verify_answer("2 + 2", "I think 205.")["ok"] is False


def test_confirmed_bug_correct_answers_are_accepted():
    assert intelligence.verify_answer("2 + 2", "The answer is 4.")["ok"] is True
    assert intelligence.verify_answer("12 * 17", "That is 204.")["ok"] is True
    # 4 and 4.0 are mathematically equivalent.
    assert intelligence.verify_answer("2 + 2", "4.0")["ok"] is True
    assert intelligence.verify_answer("what is 12 * 17?", "204")["ok"] is True


def test_confirmed_bug_empty_output_rejected():
    assert "empty_output" in intelligence.verify_answer("hi", "  ")["issues"]


def test_large_integers_exact_no_float_precision_loss():
    # Float arithmetic would corrupt these; Decimal keeps them exact.
    assert intelligence.evaluate_expression(
        "123456789 * 987654321") == 121932631112635269
    assert intelligence.evaluate_expression(
        "99999999999999999999 + 1") == 100000000000000000000
    assert intelligence.evaluate_expression(
        "100000000000000000000 / 5") == 20000000000000000000
    assert intelligence.verify_answer(
        "123456789 * 987654321", "121932631112635269")["ok"] is True


def test_division_by_zero_rejected():
    assert intelligence._simple_math("10 / 0") is None
    assert intelligence.evaluate_expression("1 / 0") is None


def test_expression_parser_operators():
    assert intelligence.evaluate_expression("(2 + 3) * 4") == 20
    assert intelligence.evaluate_expression("2 ^ 10") == 1024
    assert intelligence.evaluate_expression("sqrt(16)") == 4
    assert intelligence.evaluate_expression("50%") == 0.5
    assert intelligence.evaluate_expression("15% of 200") == 30
    assert intelligence.evaluate_expression("avg(2, 4, 6)") == 4
    assert intelligence.evaluate_expression("-3 + -4") == -7
    assert intelligence.evaluate_expression("round(3.14159, 2)") == 3.14
    assert intelligence.evaluate_expression("mod(10, 3)") == 1


def test_expression_parser_rejects_invalid():
    assert intelligence.evaluate_expression("hello world") is None
    assert intelligence.evaluate_expression("2 +") is None
    assert intelligence.evaluate_expression("(2 + 3") is None


def test_final_answer_not_any_occurrence():
    # The committed final answer is what is validated, not any number in the text.
    assert intelligence.verify_answer("10 / 3", "It could be 3, but the answer is 5.")["ok"] is False
    assert intelligence.verify_answer("10 / 2", "The answer is 5 because 10 / 2 = 5.")["ok"] is True
    assert intelligence.verify_answer("100 / 3", "About 33.333333.")["ok"] is True


def test_scientific_notation_small_decimals():
    assert intelligence.verify_answer("1 / 22727", "The answer is 0.000044.")["ok"] is True
