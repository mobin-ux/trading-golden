"""Build one internal snapshot from many provider quotes.

XAU uses a fallback chain. Inside a tier, the surviving quotes are median-aggregated.
Rial quotes never reach this layer; parsers already converted them to Toman.
"""

from __future__ import annotations

from datetime import datetime, timezone

from goldarb.config import Settings
from goldarb.market.aggregate import collapse, screen_quotes
from goldarb.models import InstrumentState, RawQuote
from goldarb.units import eighteen_k_from_mesghal


XAU_TIERS = (
    ("spot", {"swissquote", "goldapi", "metalsdev"}),
    ("proxy", {"binance", "nobitex"}),
    ("futures", {"yahoo"}),
    ("last", {"tgju"}),
)


class MarketBook:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.previous: dict[str, float] = {}

    def build(self, quotes: list[RawQuote], asof: datetime | None = None) -> dict[str, InstrumentState]:
        asof = asof or datetime.now(timezone.utc)
        grouped: dict[str, list[RawQuote]] = {}
        for quote in quotes:
            grouped.setdefault(quote.instrument, []).append(quote)
        states: dict[str, InstrumentState] = {}
        for instrument, rule in self.settings.rules.items():
            if instrument == "xau_usd":
                states[instrument] = self._xau(grouped.get("xau_usd", []) + self._paxg_as_xau(grouped), rule, asof)
                continue
            if instrument == "gold_18k":
                states[instrument] = self._gold(grouped, rule, asof)
                continue
            bucket = [quote for quote in grouped.get(instrument, []) if quote.instrument == instrument]
            # paxg_usdt from binance is also a proxy; keep it on the instrument.
            fresh, notes = screen_quotes(
                bucket,
                rule=rule,
                asof=asof,
                previous=self.previous.get(instrument),
                mad_z=self.settings.mad_z,
            )
            state = collapse(instrument, "USD" if instrument in {"xau_usd", "paxg_usdt"} else "TOMAN", fresh, rule=rule, asof=asof, notes=notes)
            states[instrument] = state
            if state.mid is not None and state.quality != "bad":
                self.previous[instrument] = state.mid
        return states

    def _paxg_as_xau(self, grouped: dict[str, list[RawQuote]]) -> list[RawQuote]:
        proxies = []
        for quote in grouped.get("paxg_usdt", []):
            if quote.source in {"binance", "nobitex"} and quote.mid is not None:
                proxies.append(
                    RawQuote(
                        instrument="xau_usd",
                        source=quote.source,
                        currency="USD",
                        ts=quote.ts,
                        bid=quote.bid,
                        ask=quote.ask,
                        last=quote.last or quote.mid,
                        basis="paxg_proxy",
                    )
                )
        return proxies

    def _xau(self, quotes: list[RawQuote], rule, asof: datetime) -> InstrumentState:
        chosen: list[RawQuote] = []
        notes: list[str] = []
        for _name, sources in XAU_TIERS:
            tier = [quote for quote in quotes if quote.source in sources]
            fresh, tier_notes = screen_quotes(
                tier,
                rule=rule,
                asof=asof,
                previous=self.previous.get("xau_usd"),
                mad_z=self.settings.mad_z,
            )
            notes.extend(tier_notes)
            if fresh:
                chosen = fresh
                if _name != "spot":
                    notes.append(f"xau fallback tier {_name}")
                break
        state = collapse("xau_usd", "USD", chosen, rule=rule, asof=asof, notes=notes)
        if state.mid is not None and state.quality != "bad":
            self.previous["xau_usd"] = state.mid
        return state

    def _gold(self, grouped: dict[str, list[RawQuote]], rule, asof: datetime) -> InstrumentState:
        direct = list(grouped.get("gold_18k", []))
        fresh, notes = screen_quotes(
            direct,
            rule=rule,
            asof=asof,
            previous=self.previous.get("gold_18k"),
            mad_z=self.settings.mad_z,
        )
        if fresh:
            state = collapse("gold_18k", "TOMAN", fresh, rule=rule, asof=asof, notes=notes)
        else:
            derived = self._from_mesghal(grouped, asof)
            extra = list(notes)
            extra.append("18k derived from mesghal / 4.3318")
            if derived is None:
                state = collapse("gold_18k", "TOMAN", [], rule=rule, asof=asof, notes=extra)
            else:
                screened, more = screen_quotes(
                    [derived],
                    rule=rule,
                    asof=asof,
                    previous=self.previous.get("gold_18k"),
                    mad_z=self.settings.mad_z,
                )
                state = collapse("gold_18k", "TOMAN", screened, rule=rule, asof=asof, notes=extra + more)
        if state.mid is not None and state.quality != "bad":
            self.previous["gold_18k"] = state.mid
        return state

    def _from_mesghal(self, grouped: dict[str, list[RawQuote]], asof: datetime) -> RawQuote | None:
        mes = grouped.get("mesghal") or []
        rule = self.settings.rules["mesghal"]
        fresh, _notes = screen_quotes(
            mes,
            rule=rule,
            asof=asof,
            previous=self.previous.get("mesghal"),
            mad_z=self.settings.mad_z,
        )
        if not fresh or fresh[0].mid is None:
            return None
        price = eighteen_k_from_mesghal(fresh[0].mid)
        return RawQuote(
            instrument="gold_18k",
            source=fresh[0].source + "_mesghal",
            currency="TOMAN",
            ts=fresh[0].ts,
            last=price,
            basis="derived_mesghal",
        )
