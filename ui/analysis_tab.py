"""
Analysis tab: technical chart + signal cards for any ticker.

Layout
------
  ┌─ Splitter ──────────────────────────────────────────────────────────────┐
  │  Left: ChartWidget (price/RSI/MACD)                                     │
  │        + Static indicator legend                                         │
  │  Right: company header, overall badge, metric cards,                     │
  │         indicator signal cards (static) OR per-day hover panel          │
  └──────────────────────────────────────────────────────────────────────────┘

Hover behaviour
---------------
  When mouse is over the chart, a vertical crosshair follows the cursor.
  The right panel switches to show per-day computed signals for the hovered date.
  When mouse leaves the chart the right panel restores to the current analysis.
"""

import contextlib
from datetime import datetime, timezone

import pandas as pd
from PyQt6.QtCore import QStringListModel, Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QCompleter,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from analysis.technical import (
    NO_RECONSTRUIBLES_POR_DIA,
    aggregate_signals,
    get_support_resistance,
    technical_signals_at,
    to_yahoo_level,
)
from config.logging_config import get_logger
from config.settings_manager import settings
from ui.analysis.catalog import (
    COMPLETION_LIST as _COMPLETION_LIST,
)
from ui.analysis.catalog import (
    PERIODS,
)

# Sub-components extracted from this file in the refactor pass. Importing
# them here keeps every external ``from ui.analysis_tab import …`` call-site
# working unchanged (they re-export below).
from ui.analysis.labels import (
    YAHOO_COLORS as _YAHOO_COLORS,
)
from ui.analysis.labels import es_debil, rotulo_senal
from ui.analysis.labels import (
    get_tooltip as _tt,
)
from ui.analysis.opinion_card import OpinionCard
from ui.analysis.recommendations_card import RecommendationsCard
from ui.analysis.signal_card import SignalCard
from ui.analysis.valuation_card import ValuationCard
from ui.analysis.worker import AnalysisWorker
from ui.chart_widget import ChartWidget
from ui.widgets import HSeparator, MetricCard, SignalBadge

log = get_logger(__name__)

# ── Tooltip content ────────────────────────────────────────────────────────────
# ``TOOLTIPS`` and the ``_tt(key)`` helper were moved to
# ``ui/analysis/labels.py`` and re-exported via the imports at the top of
# this file.


# ── Static ticker database / period mapping ──────────────────────────────────
# ``_TICKER_DB``, ``_COMPLETION_LIST`` and ``PERIODS`` were moved to
# ``ui/analysis/catalog.py`` and re-exported via the imports at the top of
# this file.


# ── Background worker / signal card ──────────────────────────────────────────
# Both ``AnalysisWorker`` and ``SignalCard`` were extracted to
# ``ui/analysis/{worker,signal_card}.py`` and are re-exported via the imports
# at the top of this file.


def ticker_del_campo(texto: str) -> str:
    """El ticker de lo que hay en el campo: ``"aapl"`` o ``"AAPL — Apple Inc."`` dan ``"AAPL"``.

    El único lugar que lo normaliza (tarea 337): el autocompletar deja el nombre de la empresa
    pegado, y antes un método lo cortaba y el otro no.
    """
    return (texto or "").split(" — ")[0].strip().upper()


# ── Main tab ───────────────────────────────────────────────────────────────────


class AnalysisTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None
        self._current_result = None  # last AnalysisResult, used to restore on hover-leave
        # Tarea 316: el df y el ticker del último análisis, para evaluar las MISMAS reglas que
        # `analyze()` en el día seleccionado.
        self._current_df = None
        self._current_ticker = ""
        self._current_tooltip = ""  # tooltip HTML for overall badge
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        # ── Search bar ───────────────────────────────────────────────────────
        search_row = QHBoxLayout()
        self.ticker_edit = QLineEdit()
        self.ticker_edit.setPlaceholderText("Ingresá un ticker para analizar (ej: AAPL, MSFT, GGAL.BA)")
        self.ticker_edit.setMinimumWidth(280)
        self.ticker_edit.setFixedHeight(40)
        self.ticker_edit.setToolTip(
            "<b>Búsqueda de ticker</b><br><br>"
            "Ingresá el símbolo bursátil del activo que querés analizar.<br><br>"
            "Ejemplos: <b>AAPL</b> (Apple), <b>MSFT</b> (Microsoft), "
            "<b>GGAL.BA</b> (Grupo Financiero Galicia — Buenos Aires).<br><br>"
            "Presioná Enter o el botón <i>Analizar</i> para comenzar."
        )
        self.ticker_edit.returnPressed.connect(self._run_analysis)
        self._setup_completer()
        search_row.addWidget(self.ticker_edit)

        self.period_combo = QComboBox()
        for label in PERIODS:
            self.period_combo.addItem(label)
        self.period_combo.setCurrentText("1 año")
        self.period_combo.setFixedHeight(40)
        self.period_combo.setMinimumWidth(110)
        self.period_combo.setToolTip(
            "<b>Período de análisis</b><br><br>"
            "Cantidad de datos históricos a descargar para calcular los indicadores.<br><br>"
            "• Períodos cortos (1-3 meses): más sensibles a movimientos recientes.<br>"
            "• Períodos largos (1-5 años): mejores para detectar tendencias de fondo "
            "y calcular Golden/Death Cross (requiere al menos 1 año)."
        )
        search_row.addWidget(self.period_combo)

        self.analyze_btn = QPushButton("Analizar")
        self.analyze_btn.setFixedHeight(40)
        self.analyze_btn.setMinimumWidth(120)
        self.analyze_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analyze_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: #4ade80;"
            "  color: #000000;"
            "  border: none;"
            "  border-radius: 20px;"
            "  padding: 0px 24px;"
            "  font-weight: 700;"
            "  font-size: 14px;"
            "  letter-spacing: 0.3px;"
            "}"
            "QPushButton:hover { background-color: #6ee7a0; }"
            "QPushButton:pressed { background-color: #22c55e; }"
            "QPushButton:disabled {"
            "  background-color: #1a3d28;"
            "  color: #4b5563;"
            "}"
        )
        self.analyze_btn.clicked.connect(self._run_analysis)
        search_row.addWidget(self.analyze_btn)
        root.addLayout(search_row)

        root.addWidget(HSeparator())

        # ── Splitter: left = chart+legend, right = signals ───────────────────
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left widget: chart on top, static indicator legend below
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        self.chart = ChartWidget()
        self.chart.setMinimumWidth(500)
        # Connect hover signal → slot in this tab
        self.chart.hover_data.connect(self._on_chart_hover)
        left_layout.addWidget(self.chart, stretch=1)

        left_layout.addWidget(self._build_legend())
        splitter.addWidget(left_widget)

        # ── Right panel ──────────────────────────────────────────────────────
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(12, 0, 0, 0)
        right_layout.setSpacing(6)

        # Company header
        self.company_label = QLabel("—")
        self.company_label.setObjectName("subtitle")
        self.company_label.setWordWrap(True)
        right_layout.addWidget(self.company_label)

        # Overall signal badge
        overall_row = QHBoxLayout()
        lbl_general = QLabel("Señal general:")
        lbl_general.setToolTip(_tt("señal_general"))
        overall_row.addWidget(lbl_general)
        self.overall_badge = SignalBadge("Hold")
        self.overall_badge.setFixedHeight(32)
        self.overall_badge.setMinimumWidth(140)
        self.overall_badge.setToolTip(_tt("señal_general"))
        overall_row.addWidget(self.overall_badge)
        overall_row.addStretch()
        right_layout.addLayout(overall_row)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("muted")
        self.summary_label.setWordWrap(True)
        self.summary_label.setToolTip(_tt("señal_general"))
        right_layout.addWidget(self.summary_label)

        # ── ML Context frame (regime + risk + probability bar) ────────────────
        self.context_frame = QFrame()
        self.context_frame.setObjectName("card")
        self.context_frame.setVisible(False)  # shown after first analysis
        ctx_layout = QVBoxLayout(self.context_frame)
        ctx_layout.setContentsMargins(10, 8, 10, 8)
        ctx_layout.setSpacing(6)

        # Row 1: regime badge + volatility + risk
        regime_row = QHBoxLayout()
        regime_row.setSpacing(8)

        regime_title = QLabel("Régimen:")
        regime_title.setStyleSheet("font-size: 11px; color: #6e7681;")
        regime_row.addWidget(regime_title)

        self.regime_lbl = QLabel("—")
        self.regime_lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #fbbf24;")
        self.regime_lbl.setToolTip(_tt("regimen"))
        regime_row.addWidget(self.regime_lbl)

        regime_row.addStretch()

        self.vol_lbl = QLabel("")
        self.vol_lbl.setStyleSheet("font-size: 11px; color: #6e7681;")
        regime_row.addWidget(self.vol_lbl)

        regime_row.addSpacing(6)

        risk_title = QLabel("Riesgo:")
        risk_title.setStyleSheet("font-size: 11px; color: #6e7681;")
        regime_row.addWidget(risk_title)

        self.risk_lbl = QLabel("—")
        self.risk_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #fbbf24;")
        regime_row.addWidget(self.risk_lbl)

        ctx_layout.addLayout(regime_row)

        # Row 2: probability bar
        self.prob_bar = QProgressBar()
        self.prob_bar.setRange(0, 100)
        self.prob_bar.setValue(50)
        self.prob_bar.setFixedHeight(22)
        self.prob_bar.setTextVisible(True)
        self.prob_bar.setToolTip(
            "<b>Puntaje de consenso de los indicadores (0-100)</b><br><br>"
            "Combina las señales de todos los indicadores (XGBoost incluido, si está "
            "disponible) ajustadas por el régimen de mercado. <b>No es una probabilidad</b>: "
            "nunca se midió contra lo que hace el precio después, y la medición más cercana "
            "(tarea 73, buy_score contra el retorno a 5 días) no encontró relación.<br><br>"
            "• ≥55: los indicadores se inclinan al alza<br>"
            "• 45-55: neutral<br>"
            "• &lt;45: los indicadores se inclinan a la baja"
        )
        self._update_prob_bar(0.50)  # neutral default
        ctx_layout.addWidget(self.prob_bar)

        right_layout.addWidget(self.context_frame)
        # ─────────────────────────────────────────────────────────────────────

        # Metric cards
        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(6)
        self.card_price = MetricCard("Precio", compact=True)
        self.card_price.setToolTip(_tt("precio_actual"))
        self.card_change = MetricCard("Cambio hoy", compact=True)
        self.card_change.setToolTip(_tt("cambio_hoy"))
        metrics_row.addWidget(self.card_price)
        metrics_row.addWidget(self.card_change)
        right_layout.addLayout(metrics_row)

        metrics_row2 = QHBoxLayout()
        metrics_row2.setSpacing(6)
        self.card_support = MetricCard("Soporte", compact=True)
        self.card_support.setToolTip(_tt("soporte"))
        self.card_resist = MetricCard("Resistencia", compact=True)
        self.card_resist.setToolTip(_tt("resistencia"))
        metrics_row2.addWidget(self.card_support)
        metrics_row2.addWidget(self.card_resist)
        right_layout.addLayout(metrics_row2)

        # Analyst recommendations + price targets (collapsible, hidden until data arrives)
        self.recommendations_card = RecommendationsCard()
        right_layout.addWidget(self.recommendations_card)

        # Valuación con fundamentals de EDGAR (tarea 383): oculta hasta que llegan datos. Display-only.
        self.valuation_card = ValuationCard()
        right_layout.addWidget(self.valuation_card)

        # Opinión de Claude (tarea 320): a pedido, con los datos de este análisis. Display-only.
        self.opinion_card = OpinionCard()
        right_layout.addWidget(self.opinion_card)

        right_layout.addWidget(HSeparator())

        # Section title (toggles between "Indicadores técnicos" and hover label)
        self.signals_title = QLabel("Indicadores técnicos")
        self.signals_title.setObjectName("subtitle")
        self.signals_title.setToolTip(
            "<b>Indicadores Técnicos</b><br><br>"
            "Cada tarjeta muestra la señal del indicador usando el sistema de 5 niveles.<br><br>"
            "• <span style='color:#22c55e'><b>● Compra Fuerte</b></span>: señal alcista intensa.<br>"
            "• <span style='color:#4ade80'><b>● Comprar</b></span>: señal alcista moderada/débil.<br>"
            "• <span style='color:#fbbf24'><b>● Mantener</b></span>: neutral.<br>"
            "• <span style='color:#fb923c'><b>● Vender</b></span>: señal bajista moderada/débil.<br>"
            "• <span style='color:#f87171'><b>● Venta Fuerte</b></span>: señal bajista intensa.<br><br>"
            "<i>Pasá el mouse sobre el gráfico para ver el análisis de cada día histórico.</i>"
        )
        right_layout.addWidget(self.signals_title)

        # Static signal cards (scroll area)
        self.signals_scroll = QScrollArea()
        self.signals_scroll.setWidgetResizable(True)
        self.signals_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.signals_container = QWidget()
        self.signals_layout = QVBoxLayout(self.signals_container)
        self.signals_layout.setSpacing(8)
        self.signals_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.signals_scroll.setWidget(self.signals_container)
        right_layout.addWidget(self.signals_scroll, stretch=1)

        # ── Hover panel (hidden until mouse enters chart) ─────────────────────
        self.hover_panel = QFrame()
        self.hover_panel.setObjectName("card")
        self.hover_panel.setVisible(False)
        hp_layout = QVBoxLayout(self.hover_panel)
        hp_layout.setContentsMargins(12, 10, 12, 10)
        hp_layout.setSpacing(6)

        hover_header_row = QHBoxLayout()
        hover_header_row.setSpacing(8)
        self.hover_date_lbl = QLabel("—")
        self.hover_date_lbl.setStyleSheet("font-weight: 700; font-size: 12px; color: #8b949e;")
        hover_header_row.addWidget(self.hover_date_lbl)
        hover_header_row.addStretch()
        self.hover_price_lbl = QLabel("")
        self.hover_price_lbl.setStyleSheet("font-weight: 700; font-size: 14px; color: #58a6ff;")
        self.hover_price_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.hover_price_lbl.setToolTip("Precio de cierre del día sobre el que está el cursor.")
        hover_header_row.addWidget(self.hover_price_lbl)
        hp_layout.addLayout(hover_header_row)

        hp_layout.addWidget(HSeparator())

        # Per-indicator rows
        self._hover_ind_widgets: dict[str, tuple[QLabel, QLabel]] = {}
        _IND_DISPLAY = [
            ("RSI", "● RSI", "#a371f7"),
            ("MACD", "● MACD", "#58a6ff"),
            ("Bollinger Bands", "● Bollinger", "#58a6ff"),
            ("Golden/Death Cross", "● SMA 50/200", "#d29922"),
            ("Volumen", "● Volumen", "#8b949e"),
        ]
        for ind_key, display_name, color in _IND_DISPLAY:
            row = QHBoxLayout()
            row.setSpacing(6)

            name_lbl = QLabel(display_name)
            name_lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600; min-width: 80px;")
            row.addWidget(name_lbl)

            val_lbl = QLabel("—")
            val_lbl.setObjectName("muted")
            val_lbl.setStyleSheet("font-size: 10px; color: #6e7681;")
            row.addWidget(val_lbl, stretch=1)

            sig_lbl = QLabel("● —")
            sig_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sig_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #fbbf24; min-width: 100px;")
            row.addWidget(sig_lbl)

            hp_layout.addLayout(row)
            self._hover_ind_widgets[ind_key] = (val_lbl, sig_lbl)

        hp_layout.addWidget(HSeparator())

        # Overall signal for the hovered day
        hover_overall_row = QHBoxLayout()
        hover_day_lbl = QLabel("Señal técnica del día:")
        hover_day_lbl.setStyleSheet("font-size: 12px; font-weight: 600;")
        hover_overall_row.addWidget(hover_day_lbl)
        self.hover_overall_sig_lbl = QLabel("● Mantener")
        self.hover_overall_sig_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #fbbf24;")
        hover_overall_row.addWidget(self.hover_overall_sig_lbl)
        hover_overall_row.addStretch()
        hp_layout.addLayout(hover_overall_row)

        # Tarea 316: lo que la señal del día NO incluye, dicho, en vez de omitirlo callado.
        note_lbl = QLabel(
            "Análisis histórico — no predictivo. Con las reglas de la señal general, sin "
            + " ni ".join(NO_RECONSTRUIBLES_POR_DIA)
            + " (se entrenan con la historia hasta hoy) y sin ponderar por régimen."
        )
        note_lbl.setWordWrap(True)
        note_lbl.setStyleSheet("font-size: 10px; color: #4b5563; font-style: italic;")
        hp_layout.addWidget(note_lbl)

        right_layout.addWidget(self.hover_panel, stretch=1)
        # ─────────────────────────────────────────────────────────────────────

        self.status_label = QLabel("")
        self.status_label.setObjectName("muted")
        right_layout.addWidget(self.status_label)

        right_panel.setMinimumWidth(300)
        right_panel.setMaximumWidth(460)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)

        root.addWidget(splitter, stretch=1)

    # ── Static indicator legend ────────────────────────────────────────────────

    # ── Probability bar ────────────────────────────────────────────────────────

    def _update_prob_bar(self, prob: float):
        """
        Update the consensus bar value, label and colour (tarea 282: es un puntaje de
        consenso, no una probabilidad — el rótulo no dice «Compra 72%»).

        prob 0-1:
          <0.35 → red   (venta)
          0.35-0.45 → orange
          0.45-0.55 → yellow (neutral)
          0.55-0.65 → light green
          >0.65 → green (compra)
        """
        val = round(prob * 100)
        self.prob_bar.setValue(val)

        if prob >= 0.65:
            color = "#22c55e"
            label = f"▲ Consenso alcista  {val}/100"
        elif prob >= 0.55:
            color = "#4ade80"
            label = f"▲ Consenso alcista  {val}/100"
        elif prob >= 0.45:
            color = "#fbbf24"
            label = f"⟶ Neutral  {val}/100"
        elif prob >= 0.35:
            color = "#fb923c"
            label = f"▼ Consenso bajista  {val}/100"
        else:
            color = "#f87171"
            label = f"▼ Consenso bajista  {val}/100"

        self.prob_bar.setFormat(label)
        self.prob_bar.setStyleSheet(f"""
            QProgressBar {{
                background: #21262d;
                border: 1px solid #30363d;
                border-radius: 6px;
                height: 22px;
                text-align: center;
                color: #e6edf3;
                font-size: 11px;
                font-weight: 600;
            }}
            QProgressBar::chunk {{
                background-color: {color};
                border-radius: 5px;
            }}
        """)

    def _build_legend(self) -> QFrame:
        """Build a compact static legend explaining all 3 chart panels."""
        frame = QFrame()
        frame.setObjectName("card")
        frame.setMaximumHeight(118)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(2)

        title = QLabel("Guía de indicadores")
        title.setStyleSheet(
            "font-weight: 700; font-size: 10px; color: #6e7681;"
            "text-transform: uppercase; letter-spacing: 0.5px;"
        )
        layout.addWidget(title)

        legend_html = (
            "<table cellspacing='1' style='font-size: 10px;'>"
            "<tr>"
            "  <td style='padding-right:6px'><span style='color:#a371f7'>● RSI</span></td>"
            "  <td style='color:#6e7681'>"
            "    &lt;30 Sobreventa <span style='color:#4ade80'>(Compra)</span>"
            "    &nbsp;·&nbsp; &gt;70 Sobrecompra <span style='color:#f87171'>(Venta)</span>"
            "    &nbsp;·&nbsp; 30-70 Neutral"
            "  </td>"
            "</tr>"
            "<tr>"
            "  <td style='padding-right:6px'><span style='color:#58a6ff'>● MACD</span></td>"
            "  <td style='color:#6e7681'>"
            "    Cruce MACD&uarr;señal = <span style='color:#4ade80'>Compra</span>"
            "    &nbsp;·&nbsp; Cruce MACD&darr;señal = <span style='color:#f87171'>Venta</span>"
            "    &nbsp;·&nbsp; Histograma = momentum"
            "  </td>"
            "</tr>"
            "<tr>"
            "  <td style='padding-right:6px'><span style='color:#58a6ff'>● BB</span></td>"
            "  <td style='color:#6e7681'>"
            "    Precio &lt; Banda inferior = <span style='color:#4ade80'>Compra</span>"
            "    &nbsp;·&nbsp; Precio &gt; Banda superior = <span style='color:#f87171'>Venta</span>"
            "    &nbsp;·&nbsp; Línea media = SMA20"
            "  </td>"
            "</tr>"
            "<tr>"
            "  <td style='padding-right:6px'><span style='color:#d29922'>● SMA</span></td>"
            "  <td style='color:#6e7681'>"
            "    Golden Cross (SMA20&uarr;SMA50) = <span style='color:#4ade80'>Alcista</span>"
            "    &nbsp;·&nbsp; Death Cross = <span style='color:#f87171'>Bajista</span>"
            "    &nbsp;·&nbsp; Tendencia de largo plazo"
            "  </td>"
            "</tr>"
            "</table>"
        )

        lbl = QLabel(legend_html)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(False)
        layout.addWidget(lbl)

        return frame

    # ── Public API ─────────────────────────────────────────────────────────────

    def analyze_ticker(self, ticker: str, period: str = "1y"):
        """Called from outside to trigger analysis for a specific ticker."""
        self.ticker_edit.setText(ticker)
        idx = list(PERIODS.values()).index(period) if period in PERIODS.values() else 3
        self.period_combo.setCurrentIndex(idx)
        self._run_analysis()

    # ── Autocomplete ───────────────────────────────────────────────────────────

    def _setup_completer(self):
        # Manual filtering via textChanged is more reliable than QCompleter.setFilterMode
        # in PyQt6 — MatchContains doesn't always work with QStringListModel.
        self._completer_model = QStringListModel()
        completer = QCompleter(self._completer_model, self.ticker_edit)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        completer.setMaxVisibleItems(9)
        self.ticker_edit.setCompleter(completer)
        completer.activated.connect(self._on_completion_selected)
        self.ticker_edit.textChanged.connect(self._update_completions)

        completer.popup().setStyleSheet("""
            QListView {
                background-color: #161b22;
                border: 1px solid #30363d;
                border-radius: 8px;
                color: #e6edf3;
                font-size: 13px;
                outline: none;
                padding: 4px 0px;
            }
            QListView::item {
                padding: 7px 14px;
                border-radius: 4px;
                min-height: 26px;
            }
            QListView::item:selected, QListView::item:hover {
                background-color: #1f6feb;
                color: #ffffff;
            }
            QScrollBar:vertical {
                background: #161b22;
                width: 6px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #30363d;
                border-radius: 3px;
                min-height: 20px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)

    def _update_completions(self, text: str):
        """Filter _COMPLETION_LIST by substring match and push results into the model."""
        # Don't filter when the text looks like a completed selection (already a clean ticker)
        if " — " in text or len(text) < 1:
            self._completer_model.setStringList([])
            return
        needle = text.lower()
        matches = [s for s in _COMPLETION_LIST if needle in s.lower()][:12]
        self._completer_model.setStringList(matches)

    def _on_completion_selected(self, text: str):
        """Extract just the ticker symbol from 'AAPL — Apple Inc.' and run analysis."""
        ticker = ticker_del_campo(text)
        # Block textChanged so setting the clean ticker doesn't re-trigger filtering
        self.ticker_edit.blockSignals(True)
        self.ticker_edit.setText(ticker)
        self.ticker_edit.blockSignals(False)
        self._run_analysis()

    # ── Internal ───────────────────────────────────────────────────────────────

    def _run_analysis(self):
        ticker = ticker_del_campo(self.ticker_edit.text())
        if not ticker:
            return
        period = PERIODS[self.period_combo.currentText()]
        self.analyze_btn.setEnabled(False)
        self.analyze_btn.setText("Analizando…")
        self.status_label.setText(f"Descargando datos para {ticker}...")
        self._clear_signals()
        self._current_result = None

        if self._worker and self._worker.isRunning():
            self._worker.quit()

        self._worker = AnalysisWorker(ticker, period)
        # El ticker va atado al worker que lo pidió (tarea 337): releerlo del campo al terminar
        # guardaba «MU — MICRON TECHNOLOGY» como ticker, o la opinión de A con el nombre de B si
        # se escribía otro mientras corría.
        self._worker.done.connect(lambda *a, t=ticker: self._on_analysis_done(*a, ticker=t))
        self._worker.start()

    def _on_analysis_done(self, df, result, price_data, company, analyst=None, valuacion=None, ticker=None):
        if ticker is None:
            ticker = ticker_del_campo(self.ticker_edit.text())
        self.analyze_btn.setEnabled(True)
        self.analyze_btn.setText("Analizar")

        # Recomendaciones de analistas (puede ser None si Yahoo no devolvió nada).
        # El card se auto-oculta si viene vacío, así que esto es seguro siempre.
        try:
            self.recommendations_card.set_data(analyst)
        except Exception:
            # No bloquear el resto del análisis si el card falla por algún motivo.
            self.recommendations_card.setVisible(False)
        # Tarea 383 — la valuación, con el mismo trato: si falla, se oculta.
        try:
            self.valuation_card.set_data(valuacion)
        except Exception:
            log.exception("Analysis: la tarjeta de valuación falló")
            self.valuation_card.setVisible(False)

        if df is None or df.empty:
            self.status_label.setText("❌ No se encontraron datos para este ticker.")
            return
        self._current_df = df
        self._current_ticker = ticker

        # Company header
        name = company.get("name", ticker) if company else ticker
        sector = company.get("sector", "") if company else ""
        self.company_label.setText(f"{name}  ·  {sector}")

        # Price cards
        if price_data:
            self.card_price.set_value(f"${price_data['price']:,.4f}")
            chg = price_data.get("change_pct")
            if chg is not None:
                self.card_change.set_value(f"{chg:+.2f}%", color="#3fb950" if chg >= 0 else "#f85149")

        # Support / resistance
        sr = get_support_resistance(df)
        if sr:
            self.card_support.set_value(f"${sr['support']:,.4f}")
            self.card_resist.set_value(f"${sr['resistance']:,.4f}")

        # Chart
        self.chart.plot_price_with_indicators(ticker, df, show_bb=settings.get("bb"))

        # Opinión de Claude (tarea 320): los datos se arman al pedirla, en el worker (lee noticias).
        # `obtenido` es cuándo llegó el precio acá, no cuándo se pide la opinión: si la pestaña
        # quedó abierta una hora, el precio es de hace una hora, y eso es lo que se dice (tarea 417).
        obtenido = datetime.now(timezone.utc)

        def _datos_para_claude(
            t=ticker, d=df, r=result, c=company, a=analyst, s_r=sr, ob=obtenido, v=valuacion
        ):
            from analysis.opinion_claude import (
                anuales_de,
                armar_datos,
                bajar_noticias,
                balance_de,
                cartera_de,
                clasificador_a_demanda,
                completar_cotizacion,
                consenso_de,
                extranjera_de,
                insiders_de,
                noticias_y_cobertura,
                pares_de,
            )
            from data.yahoo_finance import get_company_info

            noticias, cobertura = noticias_y_cobertura(
                t, clasificar=clasificador_a_demanda(), bajar=bajar_noticias
            )
            # Tarea 453: el P/E, el EPS y la beta, de Yahoo al pedir; el `company` de la pestaña es
            # el del cache de 7 días, que no los guarda.
            c = completar_cotizacion(c, get_company_info(t, fresco=True))
            # Tarea 504: el consenso de antes del último balance necesita la fecha del balance.
            bal = balance_de(t)

            return armar_datos(
                t,
                d,
                r,
                c,
                a,
                noticias,
                s_r,
                obtenido=ob,
                valuacion=v,
                anuales=anuales_de(t),
                balance=bal,
                pares=pares_de(t, c, d),
                cobertura_noticias=cobertura,
                # Tarea 421: la posición real, de «Mis Acciones», leída al pedir la opinión.
                cartera=cartera_de(),
                # Tarea 506: las operaciones de directivos, de Yahoo al pedir la opinión.
                insiders=insiders_de(t),
                consenso=consenso_de(t, bal),
                # Tarea 512: una emisora extranjera va sin fundamentales, y la opinión dice por qué.
                extranjera=extranjera_de(t),
            )

        self.opinion_card.set_contexto(ticker, _datos_para_claude)

        # Signals
        self._clear_signals()
        if result:
            self._current_result = result
            dynamic_tt = self._make_signal_tooltip(result)
            self._current_tooltip = dynamic_tt
            self.overall_badge.set_signal(
                result.yahoo_level, debil=es_debil(result.overall_signal, result.overall_strength)
            )
            self.overall_badge.setToolTip(dynamic_tt)
            self.summary_label.setToolTip(dynamic_tt)
            self.summary_label.setText(result.summary)
            for sig in result.signals:
                card = SignalCard(sig, self.signals_container)
                self.signals_layout.addWidget(card)
        else:
            self.summary_label.setText("Datos insuficientes para análisis técnico.")

        # ── ML context frame ─────────────────────────────────────────────────
        if result and result.market_context:
            ctx = result.market_context
            self.regime_lbl.setText(f"{ctx.regime_icon} {ctx.regime_es}")
            self.regime_lbl.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {ctx.regime_color};")
            self.vol_lbl.setText(f"Vol. {ctx.annual_volatility:.1f}%")
            self.risk_lbl.setText(ctx.risk_es)
            self.risk_lbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {ctx.risk_color};")
            if result.ml_probability is not None:
                self._update_prob_bar(result.ml_probability)
            self.context_frame.setVisible(True)
        else:
            self.context_frame.setVisible(False)

        # Ensure normal view is shown
        self.signals_title.setText("Indicadores técnicos")
        self.signals_scroll.setVisible(True)
        self.hover_panel.setVisible(False)

        self.status_label.setText(
            "Análisis completado · pasá el mouse sobre el gráfico para el análisis histórico diario"
        )

    def _clear_signals(self):
        while self.signals_layout.count():
            item = self.signals_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    # ── Chart hover ────────────────────────────────────────────────────────────

    def _on_chart_hover(self, data):
        """
        Slot connected to ChartWidget.hover_data.
        data=None → restore normal analysis view.
        data=dict → show per-day indicator signals for that date.
        """
        if data is None:
            # Restore normal view
            self.signals_title.setText("Indicadores técnicos")
            self.signals_scroll.setVisible(True)
            self.hover_panel.setVisible(False)
            if self._current_result:
                r = self._current_result
                self.overall_badge.set_signal(
                    r.yahoo_level, debil=es_debil(r.overall_signal, r.overall_strength)
                )
                if self._current_tooltip:
                    self.overall_badge.setToolTip(self._current_tooltip)
                self.summary_label.setText(self._current_result.summary)
            return

        # Switch to hover panel
        self.signals_scroll.setVisible(False)
        self.hover_panel.setVisible(True)

        # Date header
        date = data.get("date")
        if date is not None:
            try:
                date_str = pd.Timestamp(date).strftime("%d %b %Y")
            except Exception:
                date_str = str(date)
            self.signals_title.setText(f"Análisis del {date_str}")
            self.hover_date_lbl.setText(f"📅 {date_str}")

        # Precio del día hover (con cambio vs. día anterior si está disponible)
        close = data.get("close")
        if close is not None:
            price_html = f"${close:,.4f}"
            try:
                idx = data.get("idx")
                hd = getattr(self.chart, "_hover_data", None)
                if idx is not None and hd is not None and idx > 0:
                    import math as _math

                    prev = float(hd["close"].iloc[idx - 1])
                    if not _math.isnan(prev) and prev != 0:
                        chg_pct = (close - prev) / prev * 100
                        color = "#3fb950" if chg_pct >= 0 else "#f85149"
                        sign = "+" if chg_pct >= 0 else ""
                        price_html = (
                            f"<span style='color:#58a6ff'>${close:,.4f}</span>"
                            f"&nbsp;<span style='color:{color}; font-size:11px;'>"
                            f"({sign}{chg_pct:.2f}%)</span>"
                        )
            except Exception:
                pass
            self.hover_price_lbl.setTextFormat(Qt.TextFormat.RichText)
            self.hover_price_lbl.setText(price_html)
        else:
            self.hover_price_lbl.setText("")

        # Compute per-day signals
        day_sigs = self._compute_day_signals(data)

        # Update indicator rows
        for ind_key, (val_lbl, sig_lbl) in self._hover_ind_widgets.items():
            match = next((s for s in day_sigs if s.indicator == ind_key), None)
            if match:
                yahoo = to_yahoo_level(match.signal, match.strength)
                color = _YAHOO_COLORS.get(yahoo, "#fbbf24")
                label = rotulo_senal(match.signal, match.strength)
                sig_lbl.setText(f"● {label}")
                sig_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {color}; min-width: 100px;")
                desc = match.description
                val_lbl.setText(desc[:38] + "…" if len(desc) > 38 else desc)
                val_lbl.setToolTip(desc)
            else:
                sig_lbl.setText("● —")
                sig_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #4b5563; min-width: 100px;")
                val_lbl.setText("Sin datos")

        # La señal técnica del día, con la agregación de `analyze()` (sin régimen: el de un día
        # pasado no se reconstruye). NO pisa el badge de «Señal general» (tarea 316): ese badge
        # es el del análisis completo, y la línea de conteos de abajo también; pintar ahí otra
        # señal dejaba «Compra Fuerte» arriba de «2 alcistas · 1 bajistas · 4 neutrales».
        if day_sigs:
            day_overall, day_str, _conf = aggregate_signals(day_sigs, None)
            day_yahoo = to_yahoo_level(day_overall, day_str)
            day_color = _YAHOO_COLORS.get(day_yahoo, "#fbbf24")
            day_label = rotulo_senal(day_overall, day_str)
            self.hover_overall_sig_lbl.setText(f"● {day_label}")
            self.hover_overall_sig_lbl.setStyleSheet(
                f"font-size: 13px; font-weight: 700; color: {day_color};"
            )
        else:
            self.hover_overall_sig_lbl.setText("● —")

    def _compute_day_signals(self, data: dict) -> list:
        """Las señales técnicas de ``analyze()`` en el día seleccionado (tarea 316).

        Antes era una reimplementación propia de la UI —cuatro indicadores, el cruce SMA20/50,
        Bollinger *Vender* entre la media y la banda superior— y MU el 2026-10-05 daba *Compra
        Fuerte* con el día seleccionado contra *Mantener* sin seleccionar. Ahora es la misma
        función que usa ``analyze()``, evaluada en ese día; el día se ubica por FECHA en el df
        del análisis, no por la posición del gráfico.
        """
        df = getattr(self, "_current_df", None)
        fecha = data.get("date")
        if df is None or fecha is None:
            return []
        try:
            pos = df.index.get_indexer([pd.Timestamp(fecha)])[0]
        except Exception:
            return []
        if pos < 0:
            return []
        return technical_signals_at(getattr(self, "_current_ticker", ""), df, int(pos))

    # ── Dynamic signal tooltip ─────────────────────────────────────────────────

    def _make_signal_tooltip(self, result) -> str:
        """Build an HTML tooltip explaining why the overall rating was assigned."""
        _LABELS = {
            "Strong Buy": "Compra Fuerte",
            "Buy": "Comprar",
            "Hold": "Mantener",
            "Underperform": "Vender",
            "Sell": "Venta Fuerte",
        }
        _SIG_COLOR = {
            "Strong Buy": "#22c55e",
            "Buy": "#4ade80",
            "Hold": "#fbbf24",
            "Underperform": "#fb923c",
            "Sell": "#f87171",
        }
        _DIR_COLOR = {"BUY": "#4ade80", "SELL": "#f87171", "HOLD": "#fbbf24"}
        _DIR_ARROW = {"BUY": "↑", "SELL": "↓", "HOLD": "→"}
        _DIR_LABEL = {"BUY": "Alcista", "SELL": "Bajista", "HOLD": "Neutral"}

        yahoo = result.yahoo_level
        color = _SIG_COLOR.get(yahoo, "#fbbf24")
        label = _LABELS.get(yahoo, yahoo)

        html = f"<b style='color:{color}; font-size:13px;'>● {label}</b><br><br>"

        html += "<b>Indicadores:</b><br>"
        for sig in result.signals:
            dc = _DIR_COLOR.get(sig.signal, "#fbbf24")
            arrow = _DIR_ARROW.get(sig.signal, "→")
            dlbl = _DIR_LABEL.get(sig.signal, sig.signal)
            str_txt = {"STRONG": "fuerte", "MODERATE": "moderada", "WEAK": "débil"}.get(sig.strength, "")
            html += (
                f"&nbsp;• <b>{sig.indicator}</b> — "
                f"<span style='color:{dc}'><b>{arrow} {dlbl}</b> {str_txt}</span><br>"
                f"&nbsp;&nbsp;&nbsp;<i style='color:#8b949e'>{sig.description}</i><br>"
            )

        buy_sigs = [s for s in result.signals if s.signal == "BUY"]
        sell_sigs = [s for s in result.signals if s.signal == "SELL"]
        hold_sigs = [s for s in result.signals if s.signal == "HOLD"]

        html += "<br><b>¿Por qué esta calificación?</b><br>"
        if buy_sigs and not sell_sigs:
            html += (
                f"<span style='color:#4ade80'>"
                f"{len(buy_sigs)} indicador{'es' if len(buy_sigs) > 1 else ''} "
                f"alcista{'s' if len(buy_sigs) > 1 else ''}"
                f"</span> sin señales bajistas."
            )
        elif sell_sigs and not buy_sigs:
            html += (
                f"<span style='color:#f87171'>"
                f"{len(sell_sigs)} indicador{'es' if len(sell_sigs) > 1 else ''} "
                f"bajista{'s' if len(sell_sigs) > 1 else ''}"
                f"</span> sin señales alcistas."
            )
        elif buy_sigs and sell_sigs:
            WEIGHTS = {"STRONG": 3, "MODERATE": 2, "WEAK": 1}
            bs = sum(WEIGHTS[s.strength] for s in buy_sigs)
            ss = sum(WEIGHTS[s.strength] for s in sell_sigs)
            if bs > ss:
                html += (
                    f"<span style='color:#4ade80'>Score alcista ({bs})</span> supera al "
                    f"<span style='color:#f87171'>bajista ({ss})</span>."
                )
            elif ss > bs:
                html += (
                    f"<span style='color:#f87171'>Score bajista ({ss})</span> supera al "
                    f"<span style='color:#4ade80'>alcista ({bs})</span>."
                )
            else:
                html += "Empate entre señales alcistas y bajistas → Mantener."
        else:
            html += "Todos los indicadores en zona neutral."

        if hold_sigs:
            html += (
                f" {len(hold_sigs)} neutral{'es' if len(hold_sigs) > 1 else ''} "
                f"({'<i>' + ', '.join(s.indicator for s in hold_sigs) + '</i>'})"
                f" no suman al score."
            )

        html += (
            f"<br><br>"
            f"<span style='color:#8b949e'>Confianza: <b>{result.confidence_score:.0f}%</b> "
            f"· {len(result.signals)} indicadores analizados</span><br>"
            f"<i style='color:#4b5563'>No es asesoramiento financiero.</i>"
        )
        return html

    # ── Lifecycle ────────────────────────────────────────────────────────────
    def closeEvent(self, event):
        """Release matplotlib resources held by the chart on tab destruction."""
        with contextlib.suppress(Exception):
            self.chart.cleanup()
        super().closeEvent(event)
