"""Offline quick-reference cards: shared answers, selection, withdrawal and late slips."""
from tests import GalleryTest


class ReferenceCardTests(GalleryTest):
    def slips(self):
        """Record a small pool of original front-desk questions."""
        for number, (query, context) in enumerate([
            ("Where is lamp crystal?", {}),
            ("lamp crystal", {"hall": "NORTH-HALL"}),
            ("Glow Spar", {}),
            ("Quartzite", {}),
        ], 1):
            self.command("search", {"request_id": f"SLIP-{number}", "query": query, **context}, "viewer")

    def issue(self, limit=4, role="operator"):
        self.slips()
        return self.command("issue-cards", {"limit": limit}, role)

    def cards(self):
        return self.command("list-cards", {})

    # ------------------------------------------------------------------ sharing

    def test_same_answer_questions_share_a_card(self):
        issued = self.issue()
        card = next(item for item in issued["cards"] if item["answer"]["kind"] == "mineral")
        questions = {(phrase["query_text"], phrase["hall"]) for phrase in card["phrasings"]}
        self.assertEqual(
            questions,
            {("Where is lamp crystal?", "ALL"), ("lamp crystal", "NORTH-HALL")},
        )
        self.assertEqual(len(issued["cards"]), 2)
        self.assertEqual(issued["cards"][0]["answer_digest"] == card["answer_digest"], True)

    def test_ambiguous_wording_keeps_both_minerals_and_asks_context(self):
        issued = self.issue()
        ambiguous = next(item for item in issued["cards"] if item["answer"]["kind"] == "ambiguous")
        self.assertEqual(ambiguous["minerals"], ["MIN-FLUORITE", "MIN-QUARTZ"])
        self.assertEqual(ambiguous["answer"]["missing_context"], ["region", "hall"])

    def test_librarian_limit_bounds_the_number_of_cards(self):
        issued = self.issue(limit=1)
        self.assertEqual(len(issued["cards"]), 1)
        self.assertEqual(issued["limit"], 1)
        # The single card must cover as many distinct questions as possible.
        self.assertEqual(issued["coverage"]["covered_phrasings"], 2)

    # ------------------------------------------------------------------ discards

    def test_discard_reason_explains_skipped_wording(self):
        issued = self.issue()
        discarded = issued["discards"][0]
        self.assertEqual(discarded["query_text"], "Quartzite")
        self.assertEqual(discarded["reason"], "unlisted")
        self.assertIn("No signed dictionary entry", discarded["detail"])
        self.assertEqual(issued["coverage"]["discarded_phrasings"], 1)

    def test_unknown_wording_lookup_is_discarded_and_needs_network(self):
        self.issue()
        answer = self.command("reference-card", {"query": "Quartzite"}, "viewer")
        self.assertEqual(answer["state"], "discarded")
        self.assertEqual(answer["discards"][0]["reason"], "unlisted")
        self.assertTrue(answer["online_required"])

    # ------------------------------------------------------------------ online boundary

    def test_cabinet_question_on_a_card_waits_for_network(self):
        self.issue()
        answer = self.command("reference-card", {"query": "Where is lamp crystal?"}, "viewer")
        self.assertEqual(answer["state"], "card")
        self.assertEqual(answer["cards"][0]["answer"]["kind"], "mineral")
        self.assertTrue(answer["online_required"])
        self.assertFalse(answer["cabinet_offline"])

    def test_unpocketed_question_has_no_card(self):
        self.issue()
        answer = self.command("reference-card", {"query": "winter beam"}, "viewer")
        self.assertEqual(answer["state"], "missing")
        self.assertTrue(answer["online_required"])

    def test_card_lookup_shows_usable_cards_and_their_scope(self):
        self.issue()
        card = self.command("reference-card", {"query": "glow spar"}, "viewer")["cards"][0]
        self.assertEqual(card["status"], "active")
        self.assertTrue(card["usable"])
        self.assertEqual(card["phrasings"][0]["query_text"], "Glow Spar")

    # ------------------------------------------------------------------ handoff

    def test_handoff_withdraws_rejudged_card(self):
        self.issue(limit=3)
        self.draft()
        self.review({
            "edition": "GLOSS-D2", "alias": "lamp crystal", "mineral": "MIN-FLUORITE",
        }, "removed")
        self.sign()
        before = [card["id"] for card in self.cards()["cards"]]
        withdrawn = self.command("reconcile-cards", {}, "operator")["withdrawn"]
        self.assertEqual(len(withdrawn), 1)
        self.assertEqual(withdrawn[0]["reason"], "answer_changed")
        after = [card["id"] for card in self.cards()["cards"]]
        self.assertEqual(after, [card for card in before if card != withdrawn[0]["id"]])
        stale = self.command("reference-card", {"query": "lamp crystal"}, "viewer")
        self.assertEqual(stale["state"], "missing")
        self.assertTrue(stale["online_required"])

    # ------------------------------------------------------------------ late slips

    def test_late_slip_is_backfilled_against_the_card_used(self):
        self.issue()
        late = self.command("record-card-use", {
            "request_id": "OFF-17", "query": "lamp crystal", "hall": "NORTH-HALL",
        }, "operator")
        self.assertTrue(late["recorded"])
        self.assertEqual(late["card"], "CARD-01")
        self.assertEqual(late["requests"], 1)

    def test_repeated_late_slip_is_not_counted_twice(self):
        self.issue()
        body = {"request_id": "OFF-17", "query": "lamp crystal", "hall": "NORTH-HALL"}
        first = self.command("record-card-use", body, "operator")
        second = self.command("record-card-use", body, "operator")
        self.assertFalse(second["recorded"])
        card = self.command("reference-card", {"query": "lamp crystal"}, "viewer")["cards"][0]
        requests = sum(phrase["requests"] for phrase in card["phrasings"])
        # Two original questions, plus the late slip once; the retry adds nothing.
        self.assertEqual(requests, 3)

    def test_late_slip_for_a_discarded_question_is_refused(self):
        self.issue()
        with self.assertRaises(Exception):
            self.command("record-card-use", {"request_id": "OFF-77", "query": "Quartzite"}, "operator")

    # ------------------------------------------------------------------ roles

    def test_viewer_cannot_issue_cards(self):
        with self.assertRaises(Exception):
            self.command("issue-cards", {"limit": 2}, "viewer")

    def test_rederiving_the_same_pack_keeps_answers_on_screen(self):
        first = self.issue()
        second = self.command("issue-cards", {"limit": 4}, "operator")
        self.assertEqual([card["answer_digest"] for card in first["cards"]],
                         [card["answer_digest"] for card in second["cards"]])
        self.assertEqual(second["withdrawn"], [])
