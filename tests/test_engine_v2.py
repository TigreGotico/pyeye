"""Tests for v2 engine: copy_rule, unified resolution, tabling."""

import itertools
import time
from types import SimpleNamespace

import pytest

from pyeye import execute
from pyeye.term import (
    Variable, NamedNode, Literal, Existential, ListTerm, Formula, Triple,
    Binding, _next_var_id,
)
from pyeye.parser import Rule, parse_n3
from pyeye.unify import unify
from pyeye.engine import Engine, copy_rule, ContradictionError, ReasoningTimeoutError


class TestCopyRule:
    """copy_rule creates fresh Variable IDs."""

    def test_basic_copy(self):
        x = Variable("X")
        y = Variable("Y")
        body = Formula(triples=(Triple(x, NamedNode("p"), y),))
        head = Formula(triples=(Triple(y, NamedNode("q"), x),))
        rule = Rule(body=body, head=head)

        copied = copy_rule(rule)
        # Head and body should have fresh Variable IDs
        cb = copied.body.triples[0]
        ch = copied.head.triples[0]
        assert cb.subject.name == "X"
        assert cb.subject.id != x.id
        assert ch.object.name == "X"
        assert ch.object.id != x.id
        # Same variable in body and head maps to same fresh ID
        assert cb.subject.id == ch.object.id

    def test_copy_preserves_ground_terms(self):
        body = Formula(triples=(Triple(NamedNode("a"), NamedNode("p"), NamedNode("b")),))
        head = Formula(triples=(Triple(NamedNode("c"), NamedNode("q"), NamedNode("d")),))
        rule = Rule(body=body, head=head)
        copied = copy_rule(rule)
        assert copied.body.triples[0].subject == NamedNode("a")

    def test_copy_handles_listterm(self):
        x = Variable("X")
        lt = ListTerm(items=(x, Literal("1")))
        body = Formula(triples=(Triple(lt, NamedNode("sum"), Variable("R")),))
        head = Formula(triples=())
        rule = Rule(body=body, head=head)
        copied = copy_rule(rule)
        subj = copied.body.triples[0].subject
        assert isinstance(subj, ListTerm)
        assert subj.items[0].name == "X"
        assert subj.items[0].id != x.id


class TestForwardChaining:
    """Forward chaining with the new engine."""

    def test_simple_forward_rule(self):
        """{ :a :p :b } => { :b :q :c }."""
        engine = Engine(timeout_seconds=5)
        engine.add_triple(Triple(NamedNode("a"), NamedNode("p"), NamedNode("b")))
        x = Variable("X")
        y = Variable("Y")
        body = Formula(triples=(Triple(x, NamedNode("p"), y),))
        head = Formula(triples=(Triple(y, NamedNode("q"), NamedNode("c")),))
        engine.add_rule(Rule(body=body, head=head))
        engine.snapshot_initial()
        engine.run()
        derived = engine.derived_triples
        assert any(
            t.subject == NamedNode("b") and t.predicate == NamedNode("q")
            for t in derived
        )

    def test_forward_with_list_subject(self):
        """Parse and reason with list subjects."""
        doc = parse_n3("""
@prefix : <http://ex.org/> .
@prefix math: <http://www.w3.org/2000/10/swap/math#> .
:a :val 3 .
:b :val 4 .
{?X :val ?V} => {?X :has :value} .
""", source='test')
        engine = Engine(timeout_seconds=5)
        for t in doc.triples:
            engine.add_triple(t)
        for r in doc.rules:
            engine.add_rule(r)
        engine.snapshot_initial()
        engine.run()
        derived = engine.derived_triples
        assert len(derived) >= 2


class TestBackwardChaining:
    """Backward chaining with copy_rule and tabling."""

    def test_simple_backward_rule(self):
        """{ ?X :ancestor ?Y } <= { ?X :parent ?Y }."""
        engine = Engine(timeout_seconds=5)
        engine.add_triple(Triple(NamedNode("a"), NamedNode("parent"), NamedNode("b")))

        x = Variable("X")
        y = Variable("Y")
        head = Formula(triples=(Triple(x, NamedNode("ancestor"), y),))
        body = Formula(triples=(Triple(x, NamedNode("parent"), y),))
        engine.add_rule(Rule(body=body, head=head, is_backward=True))
        engine.snapshot_initial()

        query = Triple(Variable("Q"), NamedNode("ancestor"), Variable("R"))
        results = engine.backward_chain(query)
        assert len(results) >= 1

    def test_recursive_backward_with_tabling(self):
        """Transitive closure: ancestor via parent chain."""
        engine = Engine(timeout_seconds=5)
        engine.add_triple(Triple(NamedNode("a"), NamedNode("p"), NamedNode("b")))
        engine.add_triple(Triple(NamedNode("b"), NamedNode("p"), NamedNode("c")))

        x = Variable("X")
        y = Variable("Y")
        z = Variable("Z")
        # Base case: {?X :anc ?Y} <= {?X :p ?Y}
        head1 = Formula(triples=(Triple(x, NamedNode("anc"), y),))
        body1 = Formula(triples=(Triple(x, NamedNode("p"), y),))
        engine.add_rule(Rule(body=body1, head=head1, is_backward=True))

        # Recursive: {?X :anc ?Y} <= {?X :p ?Z. ?Z :anc ?Y}
        x2 = Variable("X")
        y2 = Variable("Y")
        z2 = Variable("Z")
        head2 = Formula(triples=(Triple(x2, NamedNode("anc"), y2),))
        body2 = Formula(triples=(
            Triple(x2, NamedNode("p"), z2),
            Triple(z2, NamedNode("anc"), y2),
        ))
        engine.add_rule(Rule(body=body2, head=head2, is_backward=True))
        engine.snapshot_initial()

        query = Triple(NamedNode("a"), NamedNode("anc"), Variable("R"))
        results = engine.backward_chain(query)
        # a→b (base), a→c (via b→c transitive)
        r_vals = {engine._resolve_term(r.get(query.object.id), r) for r in results}
        assert NamedNode("b") in r_vals
        assert NamedNode("c") in r_vals


class TestParseAndReason:
    """End-to-end: parse N3, run engine, check results."""

    def test_simple_derivation(self):
        doc = parse_n3("""
@prefix : <http://example.org/> .
:alice :parent :bob .
:bob :parent :carol .
{?X :parent ?Y} => {?Y :child ?X} .
""", source='test')
        engine = Engine(timeout_seconds=5)
        for t in doc.triples:
            engine.add_triple(t)
        for r in doc.rules:
            engine.add_rule(r)
        engine.snapshot_initial()
        engine.run()
        derived = engine.derived_triples
        assert any(
            t.subject == NamedNode("http://example.org/bob")
            and str(t.predicate).endswith("child")
            for t in derived
        )

    def test_timeout(self):
        """Infinite rules should timeout."""
        engine = Engine(timeout_seconds=0.1)
        engine.add_triple(Triple(NamedNode("a"), NamedNode("p"), NamedNode("b")))
        x = Variable("X")
        y = Variable("Y")
        # Rule that generates infinite triples
        body = Formula(triples=(Triple(x, NamedNode("p"), y),))
        head = Formula(triples=(Triple(y, NamedNode("p"), x),))
        engine.add_rule(Rule(body=body, head=head))
        engine.snapshot_initial()
        try:
            engine.run()
        except ReasoningTimeoutError:
            pass  # expected


class TestPremiseBlankNodes:
    """Blank nodes in a rule premise match like variables."""

    def test_bnode_premise_matches_any_node(self):
        from pyeye.term import Existential
        engine = Engine()
        b = Existential("b0")
        s = Variable("S")
        engine.add_triple(Triple(NamedNode("http://x/s"), NamedNode("http://x/p"),
                                 Existential("data1")))
        engine.add_triple(Triple(Existential("data1"), NamedNode("http://x/q"),
                                 NamedNode("http://x/v")))
        body = Formula(triples=(
            Triple(s, NamedNode("http://x/p"), b),
            Triple(b, NamedNode("http://x/q"), NamedNode("http://x/v")),
        ))
        head = Formula(triples=(Triple(s, NamedNode("http://x/ok"), NamedNode("http://x/v")),))
        engine.add_rule(Rule(body=body, head=head))
        engine.snapshot_initial()
        engine.run()
        assert any(str(t.predicate) == "http://x/ok" for t in engine.derived_triples)

    def test_head_only_bnode_kept_existential(self):
        from pyeye.term import Existential
        from pyeye.engine import _premise_existentials_to_vars
        b = Existential("fresh")
        rule = Rule(
            body=Formula(triples=(Triple(Variable("S"), NamedNode("http://x/p"),
                                         NamedNode("http://x/o")),)),
            head=Formula(triples=(Triple(Variable("S"), NamedNode("http://x/r"), b),)),
        )
        out = _premise_existentials_to_vars(rule)
        assert out.head.triples[0].object == b


def test_timeout_is_checked_inside_one_join(monkeypatch):
    """The third pattern joins 400 bindings; the clock passes the limit inside that join."""
    p = NamedNode("http://x/p")
    engine = Engine()
    for i in range(20):
        engine.add_triple(Triple(NamedNode(f"http://x/s{i}"), p, NamedNode(f"http://x/o{i}")))
    patterns = [Triple(Variable(f"S{i}"), p, Variable(f"O{i}")) for i in range(3)]
    ticks = itertools.count()
    monkeypatch.setattr("pyeye.engine._time", SimpleNamespace(monotonic=lambda: next(ticks)))
    engine._deadline = 100
    with pytest.raises(ReasoningTimeoutError):
        engine._match_patterns_sequential(patterns, {})


_PREFIX = ("@prefix : <http://x/> .\n"
           "@prefix log: <http://www.w3.org/2000/10/swap/log#> .\n")
_FACTS = _PREFIX + "\n".join(f":s{i} :p :o{i} ." for i in range(60))
_JOIN = "?a :p ?b . ?c :p ?d . ?e :p ?f . ?g :p ?h . ?i :p ?j ."


@pytest.mark.parametrize("kind", ["backward", "collectAllIn", "proof"])
def test_the_time_limit_stops_each_kind_of_search(kind, tmp_path):
    """A join of 60^5 rows takes far longer than the limit of 1 s."""
    options = {}
    rule = "{ ?a :p ?b } => { ?a :r ?b } ."
    if kind == "backward":
        rule = f"{{ :r :q ?j }} <= {{ {_JOIN} }} ."
        options = {"forward": False, "query": Triple(
            NamedNode("http://x/r"), NamedNode("http://x/q"), Variable("Z"))}
    elif kind == "collectAllIn":
        rule = f"{{ (?a {{ {_JOIN} }} ?l) log:collectAllIn ?s }} => {{ :r :q ?l }} ."
    else:
        query = tmp_path / "query.n3"
        query.write_text(f"{_PREFIX}{{ {_JOIN} }} => {{ :r :q ?j }} .")
        options = {"proof": True, "query_paths": [str(query)]}
    facts = tmp_path / "facts.n3"
    facts.write_text(_FACTS)
    start = time.monotonic()
    with pytest.raises(ReasoningTimeoutError):
        execute(data_paths=[str(facts)], rule_strings=[_PREFIX + rule], timeout_seconds=1, **options)
    assert time.monotonic() - start < 20


def test_the_time_limit_stops_the_match_of_a_quoted_graph(tmp_path):
    facts = " . ".join(f":a{i} :p :b{i}" for i in range(10))
    premise = " . ".join(f"?x{i} :p ?y{i}" for i in range(9))
    start = time.monotonic()
    with pytest.raises(ReasoningTimeoutError):
        execute(data_strings=[f"{_PREFIX}:s :says {{ {facts} }} ."],
                rule_strings=[f"{_PREFIX}{{ ?s :says {{ {premise} }} }} => {{ ?s :q :r }} ."],
                timeout_seconds=1)
    assert time.monotonic() - start < 20


def test_a_proof_that_runs_out_of_time_is_an_error(tmp_path):
    query = tmp_path / "query.n3"
    query.write_text(f"{_PREFIX}{{ :a :q ?y }} => {{ :a :ok ?y }} .")
    rule = tmp_path / "rule.n3"
    rule.write_text(f"{_PREFIX}{{ ?x :q ?y }} <= {{ (?x) :q ?y }} .")
    with pytest.raises(ReasoningTimeoutError):
        execute(rule_paths=[str(rule)], query_paths=[str(query)], proof=True, timeout_seconds=1)


def test_a_match_outside_an_engine_call_has_no_time_limit(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr("pyeye.engine._time", SimpleNamespace(monotonic=lambda: clock.now))
    p = NamedNode("http://x/p")
    graph = Formula(triples=(Triple(p, p, p),))
    engine = Engine(timeout_seconds=10)
    engine.add_triple(Triple(p, p, graph))
    engine.run()
    clock.now = 100.0
    assert unify(Triple(p, p, Formula(triples=(Triple(Variable("X"), p, p),))), Triple(p, p, graph))


def test_engine_calls_take_keyword_arguments():
    p = NamedNode("http://x/p")
    engine = Engine()
    engine.add_triple(Triple(p, p, p))
    assert [list(b.values()) for b in engine.backward_chain(query=Triple(p, p, Variable("O")))] == [[p]]


def test_a_nested_engine_call_keeps_the_outer_deadline(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr("pyeye.engine._time", SimpleNamespace(monotonic=lambda: clock.now))
    p = NamedNode("http://x/p")
    engine = Engine(timeout_seconds=10)
    with engine._time_limit():
        clock.now = 6.0
        engine.backward_chain(Triple(p, p, p))
        engine.add_triple(Triple(p, p, p))
        clock.now = 11.0
        with pytest.raises(ReasoningTimeoutError):
            engine._check_timeout()
    engine._check_timeout()
