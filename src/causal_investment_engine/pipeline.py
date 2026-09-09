from __future__ import annotations

from dataclasses import dataclass, field

from .contracts import CausalEdge, Event, Forecast
from .scoring import heuristic_materiality_score


@dataclass(slots=True)
class InMemoryResearchPipeline:
    """A minimal domain demonstrator, not a production repository."""

    events: dict[str, Event] = field(default_factory=dict)
    edges: dict[str, CausalEdge] = field(default_factory=dict)
    forecasts: dict[str, Forecast] = field(default_factory=dict)

    def add_event(self, event: Event) -> None:
        if event.event_id in self.events:
            raise ValueError(f"duplicate event_id: {event.event_id}")
        self.events[event.event_id] = event

    def add_edge(self, edge: CausalEdge) -> None:
        if edge.edge_id in self.edges:
            raise ValueError(f"duplicate edge_id: {edge.edge_id}")
        self.edges[edge.edge_id] = edge

    def add_forecast(self, forecast: Forecast) -> None:
        if forecast.event_id not in self.events:
            raise ValueError("forecast references an unknown event")
        if forecast.forecast_id in self.forecasts:
            raise ValueError(f"duplicate forecast_id: {forecast.forecast_id}")
        self.forecasts[forecast.forecast_id] = forecast

    def triage_score(
        self, event_id: str, *, exposure: float, priced_in: float
    ) -> float:
        event = self.events[event_id]
        return heuristic_materiality_score(
            confidence=event.confidence,
            novelty=event.novelty_score,
            magnitude=event.magnitude_score,
            exposure=exposure,
            priced_in=priced_in,
        )
