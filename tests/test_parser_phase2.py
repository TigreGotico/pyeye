"""Tests for Phase 2 parser features: triple terms, formula terms, paths, etc."""

from __future__ import annotations

import pytest

from pyeye.parser import parse_n3, parse_rules, ParseError
from pyeye.term import (
    NamedNode, Literal, Variable, Existential, Triple,
    TripleTerm, FormulaTerm, ListTerm, Formula,
)


NN = NamedNode
V = Variable
E = Existential
L = Literal
T = Triple
TT = TripleTerm
FT = FormulaTerm
F = Formula


class TestTripleTerm:
    """FR 2a.1: Parse triple terms ``<< S P O >>``."""

    def test_simple_triple_term(self):
        text = '@prefix : <http://ex.org/> .\n:a :about << :x :p :y >> .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.subject == NN("http://ex.org/a")
        assert t.predicate == NN("http://ex.org/about")
        assert isinstance(t.object, TripleTerm)
        assert t.object == TT(NN("http://ex.org/x"), NN("http://ex.org/p"), NN("http://ex.org/y"))

    def test_triple_term_as_subject(self):
        text = '@prefix : <http://ex.org/> .\n<< :x :p :y >> :wasStatedBy :alice .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.subject, TripleTerm)
        assert t.predicate == NN("http://ex.org/wasStatedBy")

    def test_triple_term_in_rule(self):
        text = """
@prefix : <http://ex.org/> .
{ ?S :claims << ?A :p ?B >> } => { ?S :assertsFact true } .
"""
        doc = parse_n3(text)
        assert len(doc.rules) == 1
        rule = doc.rules[0]
        # Body should contain a triple with a TripleTerm in it
        body_triple = rule.body.triples[0]
        assert isinstance(body_triple.object, TripleTerm)


class TestFormulaTerm:
    """FR 2a.2: Parse formula terms ``(| Functor Args |)``."""

    def test_simple_formula_term(self):
        text = '@prefix : <http://ex.org/> .\n:a :thinks (| :says :alice "hello" |) .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.object, FormulaTerm)
        assert t.object.functor == NN("http://ex.org/says")
        assert t.object.args == (NN("http://ex.org/alice"), L("hello"))

    def test_formula_term_no_args(self):
        text = '@prefix : <http://ex.org/> .\n:a :status (| :ok |) .'
        doc = parse_n3(text)
        t = doc.triples[0]
        assert isinstance(t.object, FormulaTerm)
        assert t.object.functor == NN("http://ex.org/ok")
        assert t.object.args == ()


class TestPathExpressions:
    """FR 2a.8: Path expressions ``:a ! :p ! :q`` expand to blank-node triples.

    N3 path syntax ``S ! P O`` expands to intermediate blank nodes; the parser
    does NOT produce a PathTerm in the predicate position.  Full path-in-predicate
    support is tracked by eyeling test_46 (passes via blank-node expansion).
    """

    def test_forward_path_expands_to_blank_nodes(self):
        """`:a ! :p :foo :target .` expands to two triples via blank-node chain.

        N3 path ``S ! P`` creates an intermediate blank node:
          S P _:b1 .
          _:b1 :foo :target .
        """
        text = '@prefix : <http://ex.org/> .\n:a ! :p :foo :target .'
        doc = parse_n3(text)
        assert len(doc.triples) == 2
        # First triple: :a :p _:bN
        t0 = doc.triples[0]
        assert t0.subject == NN("http://ex.org/a")
        assert t0.predicate == NN("http://ex.org/p")
        # Second triple: _:bN :foo :target
        t1 = doc.triples[1]
        assert t1.subject == t0.object  # same blank node
        assert t1.predicate == NN("http://ex.org/foo")
        assert t1.object == NN("http://ex.org/target")


class TestHasSugar:
    """FR 2a.4: Parse `has` syntactic sugar: `:Alice :parent has :Bob`."""

    def test_has_sugar(self):
        """`:Alice :parent has :Bob` → `:Alice :parent :Bob`."""
        text = '@prefix : <http://ex.org/> .\n:Alice :parent has :Bob .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.subject == NN("http://ex.org/Alice")
        assert t.predicate == NN("http://ex.org/parent")
        assert t.object == NN("http://ex.org/Bob")

    def test_has_with_semicolon(self):
        text = '@prefix : <http://ex.org/> .\n:Alice :name has "Alice" ; :age has 30 .'
        doc = parse_n3(text)
        assert len(doc.triples) == 2


class TestIsSugar:
    """FR 2a.3: Parse `is` syntactic sugar (same as `has`)."""

    def test_is_sugar(self):
        """`:Alice :name is "Alice"` → `:Alice :name "Alice"`."""
        text = '@prefix : <http://ex.org/> .\n:Alice :name is "Alice" .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.subject == NN("http://ex.org/Alice")
        assert t.predicate == NN("http://ex.org/name")
        assert t.object == L("Alice")


class TestOfSugar:
    """FR 2a.5: Parse `of` syntactic sugar (property inversion)."""

    def test_of_sugar(self):
        """`:Bob :child of :Alice` → `:Alice :child :Bob`."""
        text = '@prefix : <http://ex.org/> .\n:Bob :child of :Alice .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.subject == NN("http://ex.org/Alice")
        assert t.predicate == NN("http://ex.org/child")
        assert t.object == NN("http://ex.org/Bob")

    def test_of_with_semicolon(self):
        text = '@prefix : <http://ex.org/> .\n:Bob :child of :Alice ; :sibling of :Carol .'
        doc = parse_n3(text)
        assert len(doc.triples) == 2
        assert doc.triples[0].subject == NN("http://ex.org/Alice")
        assert doc.triples[1].subject == NN("http://ex.org/Carol")


class TestSetSyntax:
    """FR 2a.7: Parse set syntax ``($ a b $)``."""

    def test_set_parsed(self):
        """M5 fix: Sets are parsed as SetTerm, not RDF lists."""
        from pyeye.term import SetTerm
        text = '@prefix : <http://ex.org/> .\n:Alice :likes ($ :pizza :sushi $) .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.object, SetTerm)
        assert len(t.object.elements) == 2
        assert t.object.elements[0] == NN("http://ex.org/pizza")
        assert t.object.elements[1] == NN("http://ex.org/sushi")

    def test_empty_set(self):
        """M5 fix: Empty set is parsed as SetTerm with no elements."""
        from pyeye.term import SetTerm
        text = '@prefix : <http://ex.org/> .\n:Alice :likes ($ $) .'
        doc = parse_n3(text)
        t = doc.triples[0]
        assert isinstance(t.object, SetTerm)
        assert t.object.elements == ()


class TestImplicationInsideFormulas:
    """M4 fix: Handle implication inside formulas { {A} => {B} }."""

    def test_implication_in_formula(self):
        """{ {A} => {B} } :in :rules — implication inside formula."""
        from pyeye.term import Formula
        text = '@prefix : <http://ex.org/> . { {:a :p :b} => {:c :q :d} } :in :rules .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.subject, Formula)
        assert len(t.subject.triples) == 1
        # The inner triple has log:implies as predicate
        inner = t.subject.triples[0]
        assert "implies" in inner.predicate.value

    def test_implied_by_in_formula(self):
        """{ {A} <= {B} } :in :rules — impliedBy inside formula."""
        from pyeye.term import Formula
        text = '@prefix : <http://ex.org/> . { {:a :p :b} <= {:c :q :d} } :in :rules .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.subject, Formula)
        inner = t.subject.triples[0]
        assert "impliedBy" in inner.predicate.value

    def test_mixed_formula_content(self):
        """Formula with both regular triples and implications."""
        from pyeye.term import Formula
        text = '@prefix : <http://ex.org/> . { :a :p :b . {:c :q :d} => {:e :r :f} } :in :rules .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert isinstance(t.subject, Formula)
        # Should have 2 triples: :a :p :b and the implication
        assert len(t.subject.triples) == 2


class TestBackwardCompatibility:
    """FR 2a.9: All Phase 1 syntax still works."""

    def test_phase1_rule(self):
        text = '@prefix : <http://ex.org/> .\n{?X :p ?Y} => {?Y :q ?X} .'
        doc = parse_n3(text)
        assert len(doc.rules) == 1

    def test_phase1_data(self):
        text = '@prefix : <http://ex.org/> .\n:a :p :b .\n:c :q :d .'
        doc = parse_n3(text)
        assert len(doc.triples) == 2

    def test_phase1_semicolon(self):
        text = '@prefix : <http://ex.org/> .\n:a :p :b ; :q :c .'
        doc = parse_n3(text)
        assert len(doc.triples) == 2

    def test_phase1_comma(self):
        text = '@prefix : <http://ex.org/> .\n:a :p :b, :c, :d .'
        doc = parse_n3(text)
        assert len(doc.triples) == 3

    def test_phase1_blank_node(self):
        text = '@prefix : <http://ex.org/> .\n:a :p [ :q :r ] .'
        doc = parse_n3(text)
        # Creates a blank node with :q :r
        assert any(t.predicate == NN("http://ex.org/q") for t in doc.triples)

    def test_phase1_list(self):
        text = '@prefix : <http://ex.org/> .\n:a :p (:x :y :z) .'
        doc = parse_n3(text)
        # Lists are native ListTerms, not rdf:first/rdf:rest chains.
        assert len(doc.triples) == 1
        obj = doc.triples[0].object
        assert isinstance(obj, ListTerm)
        assert obj.items == (
            NN("http://ex.org/x"), NN("http://ex.org/y"), NN("http://ex.org/z"),
        )


class TestBooleanLiterals:
    """C1 fix: true/false parsed as xsd:boolean, not prefixed names."""

    def test_true_literal(self):
        text = '@prefix : <http://ex.org/> .\n:a :alive true .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.object == L("true", datatype=NN("http://www.w3.org/2001/XMLSchema#boolean"))

    def test_false_literal(self):
        text = '@prefix : <http://ex.org/> .\n:a :alive false .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.object == L("false", datatype=NN("http://www.w3.org/2001/XMLSchema#boolean"))

    def test_boolean_in_rule_body(self):
        text = '@prefix : <http://ex.org/> .\n{?X :alive true} => {?X :active true} .'
        doc = parse_n3(text)
        assert len(doc.rules) == 1
        rule = doc.rules[0]
        body_obj = rule.body.triples[0].object
        assert body_obj == L("true", datatype=NN("http://www.w3.org/2001/XMLSchema#boolean"))


class TestUnicodeNames:
    """C9 fix: Unicode characters in prefixed names."""

    def test_unicode_local_name(self):
        """ex:chañaral should parse correctly."""
        text = '@prefix ex: <http://ex.org/> .\nex:chañaral ex:label "Chañaral" .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        t = doc.triples[0]
        assert t.subject == NN("http://ex.org/chañaral")

    def test_unicode_variable(self):
        """Unicode variable names should work."""
        text = '@prefix : <http://ex.org/> .\n{?Ñame :p ?Val} => {?Ñame :q ?Val} .'
        doc = parse_n3(text)
        assert len(doc.rules) == 1
        rule = doc.rules[0]
        assert rule.body.triples[0].subject.name == "Ñame"


class TestIRIValidation:
    """M2 fix: IRI validation rejects forbidden characters."""

    def test_valid_iri(self):
        """Valid IRI should parse without error."""
        text = '@prefix : <http://ex.org/> .\n:a :p :b .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1

    def test_forbidden_brace(self):
        """IRI with { should be rejected."""
        from pyeye.parser import ParseError
        with pytest.raises(ParseError, match="Forbidden character"):
            parse_n3('@prefix : <http://ex.org/> .\n<a{b> :p :c .')

    def test_forbidden_pipe(self):
        """IRI with | should be rejected."""
        from pyeye.parser import ParseError
        with pytest.raises(ParseError, match="Forbidden character"):
            parse_n3('@prefix : <http://ex.org/> .\n<a|b> :p :c .')

    def test_forbidden_backslash(self):
        """IRI with \\ should be rejected."""
        from pyeye.parser import ParseError
        with pytest.raises(ParseError, match="Forbidden character"):
            parse_n3('@prefix : <http://ex.org/> .\n<a\\b> :p :c .')


class TestSPARQLStylePrefix:
    """L1 fix: SPARQL-style PREFIX without @ or dot."""

    def test_sparql_prefix_with_dot(self):
        """PREFIX ex: <url> . should work."""
        text = 'PREFIX ex: <http://ex.org/> .\nex:a ex:p ex:b .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1

    def test_sparql_prefix_without_dot(self):
        """PREFIX ex: <url> without trailing dot should work."""
        text = 'PREFIX ex: <http://ex.org/>\nex:a ex:p ex:b .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        assert doc.triples[0].subject == NN("http://ex.org/a")

    def test_sparql_prefix_empty(self):
        """PREFIX : <url> without trailing dot."""
        text = 'PREFIX : <http://ex.org/>\n:a :p :b .'
        doc = parse_n3(text)
        assert len(doc.triples) == 1
        assert doc.triples[0].subject == NN("http://ex.org/a")
