"""i18n invariants for the dashboard message catalogs."""

from issuedeck.features.dashboard.i18n import _MESSAGES

WIKI_KEYS = [
    "home.wiki_title",
    "nav.wiki",
    "nav.wiki_revision",
    "wiki.all_stages",
    "wiki.back_to_item",
    "wiki.col_id",
    "wiki.col_stage",
    "wiki.col_title",
    "wiki.col_updated",
    "wiki.empty_body",
    "wiki.empty_title",
    "wiki.filter_stage",
    "wiki.missing",
    "wiki.no_matches",
    "wiki.page_title",
    "wiki.revision",
    "wiki.revision_of",
    "wiki.revisions_title",
    "wiki.search_label",
    "wiki.search_placeholder",
    "wiki.show_all",
    "wiki.stage",
    "wiki.stage.draft",
    "wiki.stage.final",
    "wiki.stage.wontfix",
    "wiki.title",
    "wiki.updated_at",
    "wiki.view_revision",
]


def test_locale_key_sets_match():
    en_keys = set(_MESSAGES["en"])
    zh_keys = set(_MESSAGES["zh-CN"])

    assert en_keys == zh_keys


def test_no_empty_values_in_new_keys():
    # The pre-existing catalog intentionally keeps search.no_results_suffix
    # empty in en; the rule applies to the keys added with the wiki feature.
    for lang, messages in _MESSAGES.items():
        for key in WIKI_KEYS:
            value = messages[key]
            assert value is not None, (lang, key)
            assert value.strip() != "", (lang, key)


def test_wiki_keys_present():
    for lang in ("en", "zh-CN"):
        for key in WIKI_KEYS:
            assert key in _MESSAGES[lang], (lang, key)


def test_wiki_stage_keys_match_enum_values():
    # WikiPageStage is Literal["draft", "final", "wontfix"] (wiki/schemas.py)
    for lang in ("en", "zh-CN"):
        for stage in ("draft", "final", "wontfix"):
            key = f"wiki.stage.{stage}"
            assert key in _MESSAGES[lang], (lang, key)
