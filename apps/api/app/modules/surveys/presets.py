"""Editable starting points, not campaigns or fabricated results."""

from typing import Any


def starters() -> list[dict[str, Any]]:
    collections = [
        (
            "parent_end_term",
            "End of term",
            "Fundi i periudhës",
            "guardian",
            [
                ("Overall satisfaction", "Kënaqësia e përgjithshme", "overall_satisfaction"),
                ("My child enjoyed classes", "Fëmijës tim i pëlqyen orët", "other"),
                ("My child learned new skills", "Fëmija im mësoi aftësi të reja", "content"),
                ("Instructor support", "Mbështetja e instruktorit", "instructor"),
                ("Communication", "Komunikimi", "communication"),
                ("Value for money", "Vlera për çmimin", "value_for_money"),
                ("Likelihood of recommending us", "Sa ka gjasa të na rekomandoni?", "nps"),
            ],
        ),
        (
            "after_trial",
            "After the trial class",
            "Pas orës provuese",
            "guardian",
            [
                ("Trial experience", "Përvoja gjatë orës provuese", "overall_satisfaction"),
                ("Likelihood to enroll", "Sa ka gjasa të regjistroheni?", "other"),
            ],
        ),
        (
            "school_review",
            "School partner review",
            "Vlerësimi nga shkolla",
            "school_coordinator",
            [
                ("Delivery quality", "Cilësia e zhvillimit të mësimit", "overall_satisfaction"),
                ("Punctuality", "Përpikëria", "schedule"),
                ("Communication", "Komunikimi", "communication"),
                ("Student engagement", "Angazhimi i nxënësve", "content"),
                ("Would continue next year", "A do të vazhdonit vitin tjetër?", "continue"),
            ],
        ),
    ]
    result = []
    for key, en, sq, audience, items in collections:
        qs: list[dict[str, Any]] = [
            dict(
                text_en=e,
                text_sq=s,
                type="nps_0_10"
                if tag == "nps"
                else "yes_no"
                if tag == "continue"
                else "rating_1_5",
                metric_tag="other" if tag == "continue" else tag,
                required=True,
                options=[],
            )
            for e, s, tag in items
        ]
        qs.append(
            dict(
                text_en="Additional comments",
                text_sq="Komente shtesë",
                type="text",
                metric_tag="other",
                required=False,
                options=[],
            )
        )
        result.append(
            dict(key=key, title_en=en, title_sq=sq, audience=audience, anonymous=True, questions=qs)
        )
    return result
