"""Relevance error hinting.

Error strings here are real, captured from a live BigFix 11 root server while
probing inspectors (see docs/rest-endpoints.md).
"""

import json

import pytest
import requests
from fastmcp.exceptions import ToolError

from bigfix_root_mcp import errors
from bigfix_root_mcp.errors import check_relevance_envelope


def message_for(error: str) -> str:
    with pytest.raises(ToolError) as caught:
        check_relevance_envelope({"error": error})
    return str(caught.value)


class TestRelevanceHints:
    def test_original_error_is_always_preserved(self):
        assert "not defined" in message_for('The operator "firsts" is not defined.')

    @pytest.mark.parametrize("operator", ["first", "firsts", "items", "elements"])
    def test_row_limiting_operators_get_the_limit_hint(self, operator):
        message = message_for(f'The operator "{operator}" is not defined.')
        assert "limit" in message.lower()

    def test_unknown_operator_gets_a_generic_inspector_hint(self):
        message = message_for('The operator "gather url" is not defined.')
        assert "inspector" in message.lower()

    def test_singular_plural_error_gets_its_own_hint(self):
        message = message_for("Singular expression refers to nonexistent object.")
        assert "plural" in message.lower()

    def test_client_relevance_in_session_query_is_called_out(self):
        # `exists file` is client relevance; a common model mistake
        message = message_for('The operator "file" is not defined.')
        assert "client" in message.lower()

    def test_unhinted_error_still_raises_cleanly(self):
        message = message_for("A completely novel parse failure.")
        assert "novel parse failure" in message

    def test_healthy_envelope_passes_through(self):
        envelope = {"result": [1], "evaltime_ms": 2}
        assert check_relevance_envelope(envelope) is envelope


class TestHintCharacterization:
    """Pins today's _relevance_hint/_CLIENT_ONLY_INSPECTORS behavior before it
    moves upstream (issue #72)."""

    @pytest.mark.parametrize(
        "inspector",
        [
            "file",
            "folder",
            "registry",
            "regapp",
            "process",
            "running application",
            "operating system",
        ],
    )
    def test_every_client_only_inspector_gets_the_client_hint(self, inspector):
        message = message_for(f'The operator "{inspector}" is not defined.')
        assert f"'{inspector}' is a *client* relevance inspector" in message

    def test_client_only_inspector_list_is_pinned(self):
        assert errors._CLIENT_ONLY_INSPECTORS == (
            "file",
            "folder",
            "registry",
            "regapp",
            "process",
            "running application",
            "operating system",
        )

    def test_match_is_case_insensitive_and_trimmed(self):
        message = message_for('The operator " File " is not defined.')
        assert "'file' is a *client* relevance inspector" in message

    def test_plural_client_inspector_is_not_matched(self):
        # only the exact singular names are listed; "files" falls through to
        # the generic inspector hint
        message = message_for('The operator "files" is not defined.')
        assert "*client* relevance inspector" not in message
        assert "bes'-prefixed objects" in message

    def test_not_defined_without_a_quoted_name_gets_the_generic_hint(self):
        message = message_for("The operator is not defined.")
        assert "bes'-prefixed objects" in message

    def test_unrecognized_error_has_no_hint(self):
        message = message_for("Something else went wrong.")
        assert message == "Session relevance error: Something else went wrong."

    def test_envelope_without_error_is_returned_unchanged(self):
        envelope = {"result": [1]}
        assert check_relevance_envelope(envelope) is envelope


class TestSnippet:
    def test_long_text_is_truncated_with_ellipsis(self):
        out = errors._snippet("x" * 600)
        assert out == "x" * 500 + "..."

    def test_short_text_is_stripped_only(self):
        assert errors._snippet("  hi  ") == "hi"


class TestBesErrorsTranslation:
    """Pins the exception -> ToolError message mapping of bes_errors."""

    @staticmethod
    def _raise_sync(err):
        @errors.bes_errors("ctx")
        def func():
            raise err

        with pytest.raises(ToolError) as caught:
            func()
        return str(caught.value)

    def test_http_error_with_response_includes_body(self):
        response = requests.Response()
        response.status_code = 500
        response._content = b"server says no"
        err = requests.exceptions.HTTPError("500 boom", response=response)
        assert self._raise_sync(err) == (
            "ctx: BigFix HTTP error: 500 boom. Response: server says no"
        )

    def test_http_error_without_response(self):
        err = requests.exceptions.HTTPError("500 boom")
        assert self._raise_sync(err) == "ctx: BigFix HTTP error: 500 boom."

    @pytest.mark.parametrize(
        "err",
        [requests.exceptions.ConnectionError("down"), requests.exceptions.Timeout("down")],
    )
    def test_unreachable_server(self, err):
        assert self._raise_sync(err) == "ctx: cannot reach the BigFix root server: down"

    def test_json_decode_error_shows_the_document(self):
        err = json.JSONDecodeError("Expecting value", "<html>nope</html>", 0)
        assert (
            self._raise_sync(err) == "ctx: BigFix returned a non-JSON response: <html>nope</html>"
        )

    @pytest.mark.parametrize("err", [ValueError("bad id"), RuntimeError("bad id")])
    def test_value_and_runtime_errors_pass_their_message(self, err):
        assert self._raise_sync(err) == "ctx: bad id"

    @pytest.mark.parametrize("err", [AttributeError("attr"), KeyError("key")])
    def test_other_handled_errors_are_unexpected(self, err):
        assert self._raise_sync(err).startswith("ctx: unexpected error: ")

    def test_permission_error(self):
        assert self._raise_sync(PermissionError("denied")).startswith(
            "ctx: BigFix returned 403 Forbidden"
        )

    def test_unhandled_exception_propagates(self):
        @errors.bes_errors("ctx")
        def func():
            raise TypeError("not handled")

        with pytest.raises(TypeError):
            func()

    async def test_async_tool_error_passes_through_untranslated(self):
        @errors.bes_errors("ctx")
        async def func():
            raise ToolError("original")

        with pytest.raises(ToolError) as caught:
            await func()
        assert str(caught.value) == "original"

    def test_sync_tool_error_passes_through_untranslated(self):
        @errors.bes_errors("ctx")
        def func():
            raise ToolError("original")

        with pytest.raises(ToolError) as caught:
            func()
        assert str(caught.value) == "original"
