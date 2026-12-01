# Graph Report - morv  (2026-12-01)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3482 nodes · 7391 edges · 185 communities (104 shown, 81 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 326 edges (avg confidence: 0.94)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `5596184a`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
- Community 6
- Community 7
- Community 8
- Community 9
- Community 10
- Community 11
- Community 12
- Community 13
- Community 14
- Community 15
- Community 16
- Community 17
- Community 18
- Community 19
- Community 20
- Community 21
- Community 22
- Community 23
- Community 24
- Community 26
- Community 27
- Community 28
- Community 29
- Community 30
- Community 31
- Community 32
- Community 33
- Community 34
- Community 35
- Community 36
- Community 37
- Community 38
- Community 39
- Community 40
- Community 41
- Community 42
- Community 43
- Community 44
- Community 45
- Community 46
- Community 47
- Community 48
- Community 49
- Community 50
- Community 51
- Community 52
- Community 53
- Community 54
- Community 55
- Community 56
- Community 57
- Community 58
- Community 59
- Community 60
- Community 61
- Community 62
- Community 63
- Community 64
- Community 65
- Community 66
- Community 67
- Community 68
- Community 69
- Community 70
- Community 72
- Community 73
- Community 74
- Community 75
- Community 76
- Community 77
- Community 78
- Community 79
- Community 80
- Community 81
- Community 82
- Community 83
- Community 84
- Community 85
- Community 86
- Community 87
- Community 88
- Community 89
- Community 90
- Community 91
- Community 92
- Community 93
- Community 94
- Community 95
- Community 96
- Community 97
- Community 98
- Community 99
- Community 100
- Community 101
- Community 102
- Community 103
- Community 104
- Community 105
- Community 106
- Community 107
- Community 108
- Community 109
- Community 110
- Community 111
- Community 112
- Community 113
- Community 114
- Community 115
- Community 116
- Community 117
- Community 118
- Community 119
- Community 120
- Community 122
- Community 123
- Community 124
- Community 126
- Community 127
- Community 128
- Community 129
- Community 130
- Community 131
- Community 132
- Community 133
- Community 134
- Community 135
- Community 136
- Community 137
- Community 138
- Community 139
- Community 140
- Community 141
- Community 142
- Community 143
- Community 144
- Community 146
- Community 147
- Community 148
- Community 149
- Community 150
- Community 151
- Community 152
- Community 153
- Community 154
- Community 155
- Community 156
- Community 157
- Community 159

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 71 edges
2. `Modal` - 66 edges
3. `ListPage` - 52 edges
4. `PurchaseForm` - 44 edges
5. `MainWindow` - 43 edges
6. `users` - 38 edges
7. `journal_entries` - 36 edges
8. `MoneyError` - 34 edges
9. `Table` - 33 edges
10. `SetupWizard` - 32 edges

## Surprising Connections (you probably didn't know these)
- `flush_fields()` --indirect_call--> `pending()`  [INFERRED]
  ui/inventory_page.py → infra/db/migrator.py
- `CustomerStatementDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customer_statement_dialog.py → core/money.py
- `CustomerDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customers_page.py → core/money.py
- `ReverseDepositDialog` --uses--> `DepositError`  [INFERRED]
  ui/deposit_dialogs.py → infra/customer_deposits.py
- `ReverseReceiptDialog` --uses--> `ReceiptError`  [INFERRED]
  ui/receipt_dialogs.py → infra/customer_receipts.py

## Import Cycles
- None detected.

## Communities (185 total, 81 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.07
Nodes (46): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+38 more)

### Community 1 - "Community 1"
Cohesion: 0.05
Nodes (68): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, purchase_lines, purchase_lines_item, purchase_lines_no_delete, purchase_lines_no_update (+60 more)

### Community 3 - "Community 3"
Cohesion: 0.06
Nodes (29): allocate(), fmt(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix() (+21 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (39): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive(), check(), clean(), _clean_identity() (+31 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (25): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+17 more)

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (33): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+25 more)

### Community 7 - "Community 7"
Cohesion: 0.06
Nodes (28): DotError, mfg_key(), parse_dot(), size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size() (+20 more)

### Community 8 - "Community 8"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 9 - "Community 9"
Cohesion: 0.06
Nodes (4): AlertCenter, NotificationBell, SalesPage, MainWindow

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 12 - "Community 12"
Cohesion: 0.07
Nodes (27): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+19 more)

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (28): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+20 more)

### Community 15 - "Community 15"
Cohesion: 0.06
Nodes (17): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+9 more)

### Community 16 - "Community 16"
Cohesion: 0.10
Nodes (33): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), AuthError, change_own_password(), check_new_user() (+25 more)

### Community 17 - "Community 17"
Cohesion: 0.06
Nodes (5): CollectPage, ContractForm, ContractsPage, InstallmentsPage, _RowsWithKpis

### Community 18 - "Community 18"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 20 - "Community 20"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 21 - "Community 21"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 22 - "Community 22"
Cohesion: 0.09
Nodes (39): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+31 more)

### Community 23 - "Community 23"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 24 - "Community 24"
Cohesion: 0.11
Nodes (23): new_recovery_key(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file(), matches(), new_keyring() (+15 more)

### Community 26 - "Community 26"
Cohesion: 0.10
Nodes (35): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+27 more)

### Community 27 - "Community 27"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 28 - "Community 28"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 30 - "Community 30"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 31 - "Community 31"
Cohesion: 0.17
Nodes (24): BackupInfo, BackupResult, _checked_device_dek(), copy_to_usb(), create_backup(), device_dek(), device_key_state(), health() (+16 more)

### Community 32 - "Community 32"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 33 - "Community 33"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 34 - "Community 34"
Cohesion: 0.08
Nodes (6): InterestRecognitionDialog, LotPriceDialog, Modal, ReverseOpeningDialog, ReceiptDialog, ReverseDialog

### Community 36 - "Community 36"
Cohesion: 0.12
Nodes (13): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+5 more)

### Community 38 - "Community 38"
Cohesion: 0.09
Nodes (3): DocumentDraftDialog, DocumentTableDialog, _DraftFormScroll

### Community 40 - "Community 40"
Cohesion: 0.15
Nodes (17): _allocate_freight(), _check_items(), compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation, LineTax (+9 more)

### Community 41 - "Community 41"
Cohesion: 0.14
Nodes (24): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+16 more)

### Community 42 - "Community 42"
Cohesion: 0.15
Nodes (15): account_statement(), build(), credit_aging(), daily_sales(), installment_aging(), item_card(), partner_statement(), _range() (+7 more)

### Community 44 - "Community 44"
Cohesion: 0.14
Nodes (22): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, suppliers, partners (+14 more)

### Community 45 - "Community 45"
Cohesion: 0.13
Nodes (21): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+13 more)

### Community 46 - "Community 46"
Cohesion: 0.15
Nodes (13): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), next_number_preview(), _payload_hash(), post_sale(), PostedSale (+5 more)

### Community 47 - "Community 47"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 48 - "Community 48"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 49 - "Community 49"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 51 - "Community 51"
Cohesion: 0.14
Nodes (4): AdaptiveCards, FormBody, InvoiceWorkspace, scroll_content()

### Community 52 - "Community 52"
Cohesion: 0.14
Nodes (12): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+4 more)

### Community 53 - "Community 53"
Cohesion: 0.17
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 54 - "Community 54"
Cohesion: 0.15
Nodes (18): audit_log, audit_log_time, backup_runs_new, user_permissions, users, journal_entries_period_locked, period_locks, period_locks_no_delete (+10 more)

### Community 55 - "Community 55"
Cohesion: 0.12
Nodes (5): AppearanceTab, AuditTab, ShortcutsTab, ShowKeyDialog, _table()

### Community 57 - "Community 57"
Cohesion: 0.13
Nodes (6): hash_password(), verify_password(), PostedReversal, ReversalError, reverse(), reversible()

### Community 58 - "Community 58"
Cohesion: 0.17
Nodes (10): _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups(), _publish() (+2 more)

### Community 60 - "Community 60"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 61 - "Community 61"
Cohesion: 0.13
Nodes (9): ask(), chip(), confirm_discard_invoice(), document_detail(), form(), kbd(), kpi_tile(), muted() (+1 more)

### Community 62 - "Community 62"
Cohesion: 0.11
Nodes (8): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), InvoiceTotal, menu_button(), primary_button()

### Community 63 - "Community 63"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 64 - "Community 64"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 65 - "Community 65"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 66 - "Community 66"
Cohesion: 0.11
Nodes (3): DocumentEditor, PurchaseReturnEditor, ReturnEditor

### Community 69 - "Community 69"
Cohesion: 0.12
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 70 - "Community 70"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 72 - "Community 72"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 73 - "Community 73"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 75 - "Community 75"
Cohesion: 0.15
Nodes (6): ask(), Confirm, _ContentFitFilter, info(), Message, SectionedFormModal

### Community 77 - "Community 77"
Cohesion: 0.17
Nodes (3): _Receiver, run_async(), _Worker

### Community 78 - "Community 78"
Cohesion: 0.16
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 79 - "Community 79"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 80 - "Community 80"
Cohesion: 0.20
Nodes (3): ClassifyDialog, _SegmentForm, ValueDialog

### Community 83 - "Community 83"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 84 - "Community 84"
Cohesion: 0.18
Nodes (3): OpeningTab, RestoreConfirmDialog, Notice

### Community 87 - "Community 87"
Cohesion: 0.20
Nodes (3): NewUserDialog, TempPasswordDialog, UsersTab

### Community 88 - "Community 88"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 89 - "Community 89"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 90 - "Community 90"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 91 - "Community 91"
Cohesion: 0.15
Nodes (5): _selfcheck(), ChangePasswordDialog, LoginDialog, dispose(), wait_all()

### Community 92 - "Community 92"
Cohesion: 0.28
Nodes (10): _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), restore_file(), _settle_live_db(), _sidecars() (+2 more)

### Community 93 - "Community 93"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 94 - "Community 94"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 95 - "Community 95"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 96 - "Community 96"
Cohesion: 0.22
Nodes (4): _money(), _qty(), RepairDialog, _today_edit()

### Community 100 - "Community 100"
Cohesion: 0.26
Nodes (6): cumulative(), limits(), replay(), Segment, segments(), unit_values()

### Community 101 - "Community 101"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 102 - "Community 102"
Cohesion: 0.18
Nodes (6): collections(), _ledger_net(), purchases(), returns(), stock_valuation(), _tie()

### Community 103 - "Community 103"
Cohesion: 0.18
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 105 - "Community 105"
Cohesion: 0.22
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 106 - "Community 106"
Cohesion: 0.22
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 107 - "Community 107"
Cohesion: 0.25
Nodes (9): BackupError, change_backup_password(), _keyring(), prepare_keyring(), regenerate_recovery_key(), relink_device(), _save_device_key(), setup_encryption() (+1 more)

### Community 108 - "Community 108"
Cohesion: 0.31
Nodes (9): defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range, defective_disposal_lines_segment, defective_disposals, defective_disposals_immutable, defective_disposals_no_delete (+1 more)

### Community 113 - "Community 113"
Cohesion: 0.20
Nodes (4): _ContainsCompleter, search_completer(), searchable_edit(), trail_icon()

### Community 118 - "Community 118"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 119 - "Community 119"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 120 - "Community 120"
Cohesion: 0.22
Nodes (4): _bp_text(), expenses(), sales_profit(), top_items()

### Community 130 - "Community 130"
Cohesion: 0.36
Nodes (5): field(), Field, field_label(), kv_row(), ro_field()

### Community 131 - "Community 131"
Cohesion: 0.36
Nodes (4): Statement, statement(), StatementRow, unassigned()

### Community 132 - "Community 132"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 133 - "Community 133"
Cohesion: 0.32
Nodes (3): acquire(), release_all(), _try_lock()

### Community 134 - "Community 134"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 135 - "Community 135"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 136 - "Community 136"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 140 - "Community 140"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 141 - "Community 141"
Cohesion: 0.29
Nodes (3): _aligned(), income(), previous_range()

### Community 142 - "Community 142"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 146 - "Community 146"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 148 - "Community 148"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 151 - "Community 151"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

### Community 152 - "Community 152"
Cohesion: 0.70
Nodes (4): customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer

### Community 153 - "Community 153"
Cohesion: 0.70
Nodes (4): bank_reconciliations, bank_reconciliations_no_delete, bank_reconciliations_no_update, bank_reconciliations_one_per_date

## Knowledge Gaps
- **81 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `PosPage` connect `Community 2` to `Community 3`, `Community 35`, `Community 135`, `Community 104`, `Community 9`, `Community 46`, `Community 47`, `Community 115`, `Community 51`, `Community 85`, `Community 86`, `Community 117`, `Community 56`, `Community 84`, `Community 62`?**
  _High betweenness centrality (0.044) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.0655631288542681 - nodes in this community are weakly interconnected._
- **Why does `ListPage` connect `Community 29` to `Community 3`, `Community 68`, `Community 69`, `Community 5`, `Community 9`, `Community 10`, `Community 74`, `Community 76`, `Community 111`, `Community 15`, `Community 17`, `Community 145`, `Community 116`, `Community 27`, `Community 125`?**
  _High betweenness centrality (0.034) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `Modal` (e.g. with `Notice` and `BackupTab`) actually correct?**
  _`Modal` has 2 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.04684684684684685 - nodes in this community are weakly interconnected._
- **Why does `MainWindow` connect `Community 9` to `Community 2`, `Community 99`, `Community 5`, `Community 10`, `Community 43`, `Community 76`, `Community 15`, `Community 17`, `Community 50`, `Community 52`, `Community 116`, `Community 27`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._