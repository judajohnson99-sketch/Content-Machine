from django.urls import path

from . import views

urlpatterns = [
    path("<str:video_id>/review-decisions/",
         views.ReviewDecisionListCreateView.as_view(), name="review-decision-list"),
    path("<str:video_id>/visual-grade/",
         views.VisualGradeView.as_view(), name="visual-grade"),
    path("<str:video_id>/audio-grade/",
         views.AudioGradeView.as_view(), name="audio-grade"),
    path("<str:video_id>/revisions/",
         views.RevisionListCreateView.as_view(), name="revision-list"),
    path("<str:video_id>/gate/",
         views.GateView.as_view(), name="gate"),
]
