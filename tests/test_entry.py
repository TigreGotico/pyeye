"""Tests for pyeye.entry — execute() orchestration."""

from __future__ import annotations

import pytest

from pyeye.entry import execute, Result
from pyeye.term import ListTerm, Literal, NamedNode, Triple, Variable


class TestExecuteAPI:
    def test_returns_result_dataclass(self):
        r = execute()
        assert isinstance(r, Result)
        assert isinstance(r.triples, str)
        assert isinstance(r.stats, dict)
        assert isinstance(r.explains, list)

    def test_stats_fields(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
        )
        assert "steps" in r.stats
        assert "derived" in r.stats
        assert "time_ms" in r.stats

    def test_no_input_empty_result(self):
        r = execute()
        assert r.triples == ""
        assert r.stats["steps"] == 0
        assert r.stats["derived"] == 0

    def test_data_only_no_rules(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
        )
        assert r.stats["derived"] == 0
        # No derivation, nothing in default output (only derived triples)
        assert r.triples == ""

    def test_data_and_rule_separate_strings(self):
        """Data and rules can be passed as separate string lists."""
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
        )
        assert r.stats["derived"] == 1

    def test_multiple_data_strings_merged(self):
        r = execute(
            data_strings=[
                "@prefix : <http://ex.org/> .\n:a :p :b .",
                "@prefix : <http://ex.org/> .\n:c :p :d .",
            ],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
        )
        assert r.stats["derived"] == 2

    def test_multiple_rules_same_file(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b .\n:x :r :y ."],
            rule_strings=[
                "@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} .\n{?A :r ?B} => {?A :s ?B} .",
            ],
        )
        assert r.stats["derived"] == 2

    def test_prefixes_propagated_from_data(self):
        r = execute(
            data_strings=["@prefix foo: <http://foo.org/> .\nfoo:a foo:p foo:b ."],
            rule_strings=["@prefix foo: <http://foo.org/> .\n{?X foo:p ?Y} => {?X foo:q ?Y} ."],
        )
        assert "@prefix foo:" in r.triples

    def test_custom_prefixes_override(self):
        r = execute(
            data_strings=["<http://x/a> <http://x/p> <http://x/b> ."],
            rule_strings=["{?X <http://x/p> ?Y} => {?X <http://x/q> ?Y} ."],
            prefixes={"x": "http://x/"},
        )
        assert ":q" in r.triples

    def test_nope_mode_returns_data_only(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
            nope=True,
        )
        assert ":p" in r.triples
        assert ":q" not in r.triples
        assert r.stats["steps"] == 0

    def test_pass_mode_includes_input_facts(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
            pass_mode=True,
        )
        assert ":p" in r.triples
        assert ":q" in r.triples

    def test_explain_returns_proof_trees(self):
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
            explain=True,
        )
        assert len(r.explains) == 1
        assert r.explains[0].root.predicate.value.endswith("q") or r.explains[0].root.predicate.value == "q"

    def test_max_steps_one_derives_exactly_one(self):
        """max_steps=1 allows exactly 1 derivation."""
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :p :b .\n:c :p :d ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
            max_steps=1,
        )
        assert r.stats["steps"] == 1
        assert r.stats["derived"] == 1

    def test_limit_answers_stops_early(self):
        data = "@prefix : <http://ex.org/> .\n"
        for i in range(10):
            data += f":a{i} :p :b{i} .\n"
        r = execute(
            data_strings=[data],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?X :q ?Y} ."],
            limit_answers=3,
        )
        assert r.stats["derived"] == 3

    def test_custom_builtin_integration(self):
        """Custom builtin is callable and doesn't crash."""
        from pyeye.term import Variable

        def my_func(args, engine):
            if any(isinstance(a, Variable) for a in args):
                return None
            return Literal("custom_result")

        # Should not raise
        r = execute(
            data_strings=["@prefix : <http://ex.org/> .\n:a :val :b ."],
            rule_strings=["@prefix : <http://ex.org/> .\n{?X :val ?Y} => {?X :result ?Z} ."],
            builtins={"http://ex.org/result": my_func},
        )
        # The builtin returns a Literal, but ?Z is a Variable so the head
        # triple won't be ground unless the builtin is in the body.
        # This just tests that the registration mechanism works.


class TestInlineQueryRules:
    def test_impq_rule_in_rule_file_yields_answers_under_nope(self):
        r = execute(
            rule_strings=[
                "@prefix : <http://ex.org/> .\n"
                ":a :p :b .\n"
                "{?X :p ?Y} => {?X :q ?Y} .\n"
                "{?X :q ?Y} =^ {?X :answer ?Y} .\n"
            ],
            nope=True,
        )
        assert ":a :answer :b" in r.triples.replace("<http://ex.org/a>", ":a").replace(
            "<http://ex.org/answer>", ":answer").replace("<http://ex.org/b>", ":b")


class TestQueryVariables:
    DATA = "@prefix : <http://ex.org/> .\n:a :k :b . :c :k :c ."

    def test_variables_with_one_name_are_one_variable(self):
        k = NamedNode("http://ex.org/k")
        r = execute(rule_strings=[self.DATA],
                    query=Triple(Variable("W"), k, Variable("W")))
        assert r.query_answers == [{"W": NamedNode("http://ex.org/c")}]

    def test_same_name_inside_a_list(self):
        r = execute(
            rule_strings=["@prefix : <http://ex.org/> .\n(1 2) :k 1 . (3 4) :k 5 ."],
            query=Triple(ListTerm((Variable("A"), Variable("B"))),
                         NamedNode("http://ex.org/k"), Variable("A")))
        assert [{n: v.value for n, v in b.items()} for b in r.query_answers] == [
            {"A": "1", "B": "2"}]


class TestDerivedCount:
    DATA = "@prefix : <http://ex.org/> .\n:a :p :b . :c :p :d ."
    RULE = "@prefix : <http://ex.org/> .\n{ :a :p ?Y } => { :a :q ?Y } ."

    @pytest.mark.parametrize("mode", [{}, {"pass_mode": True}, {"pass_all": True}])
    def test_input_triples_are_not_derived(self, mode):
        assert execute(data_strings=[self.DATA], **mode).stats["derived"] == 0
        r = execute(data_strings=[self.DATA], rule_strings=[self.RULE], **mode)
        assert r.stats["derived"] == 1

    @pytest.mark.parametrize("pass_mode", [False, True])
    def test_entailed_triples_are_derived(self, pass_mode):
        data = ("@prefix : <http://ex.org/> . @prefix rdfs: "
                "<http://www.w3.org/2000/01/rdf-schema#> .\n"
                ":s rdfs:subPropertyOf :t . :a :s :b .")
        r = execute(data_strings=[data], entail=True, pass_mode=pass_mode)
        assert r.stats["derived"] == 1
