"""Structured outputs the ingestion LLM calls must return.

Kept to types that JSON-schema structured outputs support well: strings, ints, bools, enums and
lists. Amounts travel as strings and are parsed to ``Decimal`` in code.
"""

from enum import StrEnum

from pydantic import BaseModel, Field

from docproc import Scale


class DocumentType(StrEnum):
    ANNUAL_REPORT = "annual_report"
    PRELIMINARY_RESULTS = "preliminary_results"
    INTERIM_RESULTS = "interim_results"
    ADMISSION_DOCUMENT = "admission_document"  # prospectus, information document
    TRADING_UPDATE = "trading_update"
    AGM_STATEMENT = "agm_statement"
    CAPITAL_MARKETS = "capital_markets"  # issue of equity, fundraise, debt
    INVESTOR_PRESENTATION = "investor_presentation"
    OTHER = "other"


class DocumentClassification(BaseModel):
    document_type: DocumentType
    company_name: str = Field(description="Legal name of the company the document is about")
    is_relevant: bool = Field(
        description="True if the document helps build a financial plan for the company"
    )
    relevance_reason: str
    financial_period_end: str | None = Field(
        description="Latest financial period end covered, ISO date YYYY-MM-DD, or null"
    )
    period_months: int | None = Field(description="Length of that period in months, e.g. 12 or 6")
    currency: str | None = Field(description="ISO 4217 reporting currency, e.g. EUR, GBP")
    scale: Scale | None = Field(description="Scale of figures in the main tables")
    audited: bool
    contains_financial_statements: bool
    summary: str = Field(description="Two sentences on what the document contains")


class PageCategory(StrEnum):
    INCOME_STATEMENT = "income_statement"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    EQUITY_STATEMENT = "equity_statement"
    FINANCIAL_NOTES = "financial_notes"
    # Notes that break down balance sheet lines: creditors / payables, borrowings and their
    # maturity, leases, debtors / receivables, deferred consideration.
    BALANCE_SHEET_NOTES = "balance_sheet_notes"
    KPI = "kpi"
    SEGMENT = "segment"
    GUIDANCE = "guidance"
    STRATEGY = "strategy"
    RISKS = "risks"
    FUNDING = "funding"
    OTHER = "other"


NUMERIC_CATEGORIES = frozenset(
    {
        PageCategory.INCOME_STATEMENT,
        PageCategory.BALANCE_SHEET,
        PageCategory.CASH_FLOW,
        PageCategory.BALANCE_SHEET_NOTES,
        PageCategory.KPI,
        PageCategory.SEGMENT,
    }
)
NARRATIVE_CATEGORIES = frozenset(
    {PageCategory.GUIDANCE, PageCategory.STRATEGY, PageCategory.RISKS, PageCategory.FUNDING}
)


class PageLabel(BaseModel):
    page_number: int
    categories: list[PageCategory]
    parent_company_only: bool = Field(
        description="True if the statement on this page is the parent company only, "
        "not the consolidated group"
    )


class PageTriage(BaseModel):
    pages: list[PageLabel]


class FactKind(StrEnum):
    LINE_ITEM = "line_item"
    KPI = "kpi"
    NARRATIVE = "narrative"


class Statement(StrEnum):
    INCOME_STATEMENT = "income_statement"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    # A note that breaks a balance sheet line down (creditors, borrowings, debtors): its rows
    # are the parts behind a lump such as "Creditors: amounts falling due within one year".
    BALANCE_SHEET_NOTE = "balance_sheet_note"
    NONE = "none"


class CanonicalKey(StrEnum):
    # Income statement
    REVENUE = "revenue"
    COST_OF_SALES = "cost_of_sales"
    GROSS_PROFIT = "gross_profit"
    ADMINISTRATIVE_EXPENSES = "administrative_expenses"
    DISTRIBUTION_COSTS = "distribution_costs"
    OTHER_OPERATING_INCOME = "other_operating_income"
    EBITDA = "ebitda"
    DEPRECIATION_AMORTISATION = "depreciation_amortisation"
    OPERATING_PROFIT = "operating_profit"
    EXCEPTIONAL_ITEMS = "exceptional_items"
    FINANCE_INCOME = "finance_income"
    FINANCE_COSTS = "finance_costs"
    PROFIT_BEFORE_TAX = "profit_before_tax"
    TAX = "tax"
    NET_INCOME = "net_income"
    # Balance sheet
    INTANGIBLE_ASSETS = "intangible_assets"
    PROPERTY_PLANT_EQUIPMENT = "property_plant_equipment"
    INVESTMENTS = "investments"
    INVENTORIES = "inventories"
    TRADE_RECEIVABLES = "trade_receivables"
    OTHER_RECEIVABLES = "other_receivables"
    CASH = "cash"
    TOTAL_ASSETS = "total_assets"
    TRADE_PAYABLES = "trade_payables"
    OTHER_PAYABLES = "other_payables"
    BORROWINGS_CURRENT = "borrowings_current"
    BORROWINGS_NON_CURRENT = "borrowings_non_current"
    LEASE_LIABILITIES = "lease_liabilities"
    DEFERRED_INCOME = "deferred_income"
    DEFERRED_CONSIDERATION = "deferred_consideration"
    CURRENT_LIABILITIES = "current_liabilities"
    NON_CURRENT_LIABILITIES = "non_current_liabilities"
    TOTAL_LIABILITIES = "total_liabilities"
    NET_ASSETS = "net_assets"
    SHARE_CAPITAL = "share_capital"
    SHARE_PREMIUM = "share_premium"
    RETAINED_EARNINGS = "retained_earnings"
    OTHER_RESERVES = "other_reserves"
    TOTAL_EQUITY = "total_equity"
    # Cash flow
    CASH_FROM_OPERATIONS = "cash_from_operations"
    CAPEX = "capex"
    CAPITALISED_DEVELOPMENT = "capitalised_development"
    CASH_FROM_INVESTING = "cash_from_investing"
    PROCEEDS_SHARE_ISSUE = "proceeds_share_issue"
    PROCEEDS_BORROWINGS = "proceeds_borrowings"
    REPAYMENT_BORROWINGS = "repayment_borrowings"
    CASH_FROM_FINANCING = "cash_from_financing"
    NET_CHANGE_IN_CASH = "net_change_in_cash"
    OPENING_CASH = "opening_cash"
    CLOSING_CASH = "closing_cash"
    # KPIs
    CUSTOMER_COUNT = "customer_count"
    HEADCOUNT = "headcount"
    GROSS_MARGIN_PCT = "gross_margin_pct"
    REVENUE_GROWTH_PCT = "revenue_growth_pct"
    RECURRING_REVENUE = "recurring_revenue"
    VOLUME = "volume"
    # Anything else (use the label)
    OTHER = "other"


class ExtractedFact(BaseModel):
    kind: FactKind
    statement: Statement
    canonical_key: CanonicalKey
    label: str = Field(description="Row label or KPI name exactly as printed")
    period_end: str | None = Field(description="Period end, ISO date YYYY-MM-DD")
    period_months: int | None
    value: str | None = Field(
        description="Number exactly as printed, without currency symbol or thousands "
        "separators; negative if shown in brackets or with a minus. Null for narrative facts"
    )
    unit: str = Field(description="ISO currency code, '%', 'count', 'ratio' or 'text'")
    scale: Scale = Field(description="Scale the printed number is in")
    page_number: int
    quote: str = Field(description="Exact text from the page that contains the fact")
    text: str | None = Field(description="For narrative facts: the statement in one sentence")


class TableColumn(BaseModel):
    header: str = Field(
        description="Column heading exactly as printed, e.g. '2026' or '30 June 2025'"
    )
    period_end: str | None = Field(description="Date the column refers to, ISO YYYY-MM-DD")
    period_months: int | None = Field(
        description="12 for a full year, 6 for a half, 0 for balances at a date"
    )


class TableRow(BaseModel):
    label: str = Field(
        description="Row label exactly as printed; for an unlabelled total, "
        "the total it is (e.g. 'Current assets')"
    )
    canonical_key: CanonicalKey
    values: list[str | None] = Field(
        description="One entry per column, in column order: the number exactly as printed "
        "(digits, decimal point, minus sign if in brackets); null for a blank or '-' cell"
    )


class StatementTable(BaseModel):
    """A financial table copied row by row; dates come from its columns, not from each value."""

    page_number: int
    statement: Statement = Field(
        description="income_statement, balance_sheet or cash_flow for the primary statements; "
        "balance_sheet_note for notes breaking down creditors, borrowings, leases or debtors; "
        "none for KPI tables and other breakdowns in the notes"
    )
    title: str
    unit: str = Field(description="ISO currency code, '%', 'count' or 'ratio'")
    scale: Scale = Field(description="Scale the numbers are printed in")
    columns: list[TableColumn] = Field(description="Value columns only, left to right (no notes)")
    rows: list[TableRow]


class ExtractionResult(BaseModel):
    tables: list[StatementTable] = Field(
        default_factory=list, description="Every financial table on the pages, row by row"
    )
    facts: list[ExtractedFact] = Field(
        description="Narrative facts, and KPIs printed in sentences rather than in tables"
    )
