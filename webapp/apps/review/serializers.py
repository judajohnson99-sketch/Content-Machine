"""Request/response shapes for the review-decision API.

Mirrors scripts.project.record_review_decision()'s inputs/outputs exactly -
no transformation, no derived fields (architecture plan §8).
"""
from rest_framework import serializers

DECISION_CHOICES = ("approved", "rejected")


class ReviewDecisionRequestSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=DECISION_CHOICES)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    expected_digest = serializers.CharField()


class VisualGradeRequestSerializer(serializers.Serializer):
    """POST .../visual-grade/ body: the human's explicit claim. A boolean,
    never a default - the field is required so an empty body cannot grant."""
    production_grade = serializers.BooleanField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class VisualGradeSerializer(serializers.Serializer):
    """Mirrors the claim record scripts.project.record_visual_grade() writes."""
    utc = serializers.CharField()
    reviewer = serializers.CharField()
    notes = serializers.CharField(allow_blank=True)
    asset_count = serializers.IntegerField()
    production_grade = serializers.BooleanField()


class AudioGradeRequestSerializer(serializers.Serializer):
    """POST .../audio-grade/ body: the human's claim about the audio.

    Required boolean for the same reason the visual claim is: whether a
    synthesised track is music anyone would listen to is not a question any
    check here can answer, so an empty body must never grant it.
    """
    production_grade = serializers.BooleanField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class AudioGradeSerializer(serializers.Serializer):
    """Mirrors the claim record scripts.project.record_audio_grade() writes."""
    utc = serializers.CharField()
    reviewer = serializers.CharField()
    notes = serializers.CharField(allow_blank=True)
    production_grade = serializers.BooleanField()


class ReviewDecisionSerializer(serializers.Serializer):
    """Mirrors the entry shape record_review_decision() appends to
    metadata.json.review_history - a plain Serializer, not a
    ModelSerializer, since review history lives in a file, not a table
    (architecture plan §3: not built in Postgres for v1)."""
    utc = serializers.CharField()
    reviewer = serializers.CharField()
    decision = serializers.ChoiceField(choices=DECISION_CHOICES)
    notes = serializers.CharField(allow_blank=True)
    gate_digest = serializers.CharField()


class RevisionRequestSerializer(serializers.Serializer):
    """POST .../revisions/ body: reject with notes and start the next cut.
    The feedback is required - a revision with nothing to address is just a
    re-render, and the Produce button already does that."""
    feedback = serializers.CharField(allow_blank=False, max_length=4000)
    # Empty means "decide from my notes" (scripts.project.infer_revision_areas).
    areas = serializers.ListField(child=serializers.CharField(), allow_empty=True,
                                  required=False, default=list)
    expected_digest = serializers.CharField()
    client_request_id = serializers.UUIDField(required=False)
