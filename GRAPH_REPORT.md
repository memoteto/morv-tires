# Graph Report - morv  (2026-11-30)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3275 nodes · 6941 edges · 190 communities (106 shown, 84 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 298 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `ab67393f`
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
- Community 22
- Community 23
- Community 24
- Community 25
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
- Community 71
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
- Community 121
- Community 122
- Community 123
- Community 124
- Community 125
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
- Community 138
- Community 139
- Community 140
- Community 141
- Community 142
- Community 143
- Community 144
- Community 145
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
- Community 158
- Community 159
- Community 160
- Community 161
- Community 162
- Community 164

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 71 edges
2. `Modal` - 68 edges
3. `ListPage` - 50 edges
4. `PurchaseForm` - 44 edges
5. `MainWindow` - 43 edges
6. `users` - 37 edges
7. `journal_entries` - 35 edges
8. `Table` - 33 edges
9. `SetupWizard` - 32 edges
10. `MoneyError` - 31 edges

## Surprising Connections (you probably didn't know these)
- `flush_fields()` --indirect_call--> `pending()`  [INFERRED]
  ui/inventory_page.py → infra/db/migrator.py
- `PosPage` --uses--> `MoneyError`  [INFERRED]
  ui/pos_page.py → core/money.py
- `PosPage` --uses--> `SaleError`  [INFERRED]
  ui/pos_page.py → infra/sales.py
- `ContractForm` --uses--> `MoneyError`  [INFERRED]
  ui/installments_page.py → core/money.py
- `ContractForm` --uses--> `ContractError`  [INFERRED]
  ui/installments_page.py → infra/installments.py

## Import Cycles
- None detected.

## Communities (190 total, 84 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.07
Nodes (46): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+38 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (29): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+21 more)

### Community 3 - "Community 3"
Cohesion: 0.05
Nodes (27): DotError, mfg_key(), parse_dot(), size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size() (+19 more)

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (22): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+14 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (4): AlertCenter, NotificationBell, SalesPage, MainWindow

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (19): _check_installment_vat(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash(), post_return() (+11 more)

### Community 7 - "Community 7"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 8 - "Community 8"
Cohesion: 0.07
Nodes (22): _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total(), preview_return() (+14 more)

### Community 9 - "Community 9"
Cohesion: 0.06
Nodes (15): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+7 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 11 - "Community 11"
Cohesion: 0.09
Nodes (27): account_statement(), _bp_text(), build(), collections(), credit_aging(), daily_sales(), expenses(), income() (+19 more)

### Community 12 - "Community 12"
Cohesion: 0.09
Nodes (28): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+20 more)

### Community 13 - "Community 13"
Cohesion: 0.06
Nodes (47): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete (+39 more)

### Community 14 - "Community 14"
Cohesion: 0.09
Nodes (25): hash_password(), new_recovery_key(), verify_password(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file() (+17 more)

### Community 15 - "Community 15"
Cohesion: 0.10
Nodes (36): BackupError, BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek() (+28 more)

### Community 16 - "Community 16"
Cohesion: 0.08
Nodes (42): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+34 more)

### Community 17 - "Community 17"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 18 - "Community 18"
Cohesion: 0.12
Nodes (30): _active_managers(), audit(), AuthError, change_own_password(), check_new_user(), _check_username(), configured_permission_limit(), configured_permissions() (+22 more)

### Community 19 - "Community 19"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 20 - "Community 20"
Cohesion: 0.10
Nodes (24): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), _new_header(), post_adjustment() (+16 more)

### Community 22 - "Community 22"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 23 - "Community 23"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 24 - "Community 24"
Cohesion: 0.10
Nodes (17): allocate(), check_payments(), Payment, SaleRuleError, _check_customer(), _check_items(), _check_pricing(), compute_sale_totals() (+9 more)

### Community 25 - "Community 25"
Cohesion: 0.09
Nodes (4): opener_button(), icon(), party_field(), phone_query()

### Community 26 - "Community 26"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 27 - "Community 27"
Cohesion: 0.13
Nodes (16): applied_deposits(), cash_refunded(), collected_unrefunded(), customer_balance(), deposit_balance(), _digest(), history(), _key() (+8 more)

### Community 28 - "Community 28"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 30 - "Community 30"
Cohesion: 0.17
Nodes (18): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+10 more)

### Community 32 - "Community 32"
Cohesion: 0.15
Nodes (18): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+10 more)

### Community 33 - "Community 33"
Cohesion: 0.09
Nodes (3): QuickPartyDialog, QuickCustomerDialog, _NewSupplierDialog

### Community 34 - "Community 34"
Cohesion: 0.11
Nodes (5): FormBody, HeaderPlacement, InvoiceWorkspace, PageFrame, scroll_content()

### Community 35 - "Community 35"
Cohesion: 0.13
Nodes (3): PartyInfoStrip, PartyPopup, PartySearch

### Community 36 - "Community 36"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 38 - "Community 38"
Cohesion: 0.11
Nodes (3): ReverseInterestDialog, Modal, ReverseDialog

### Community 39 - "Community 39"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 40 - "Community 40"
Cohesion: 0.10
Nodes (5): reconcile(), record_in_tx(), is_complete(), run_first_setup(), SetupError

### Community 42 - "Community 42"
Cohesion: 0.16
Nodes (22): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+14 more)

### Community 43 - "Community 43"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 44 - "Community 44"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 45 - "Community 45"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 46 - "Community 46"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 48 - "Community 48"
Cohesion: 0.12
Nodes (4): NewUserDialog, ShowKeyDialog, TempPasswordDialog, UsersTab

### Community 49 - "Community 49"
Cohesion: 0.17
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 50 - "Community 50"
Cohesion: 0.15
Nodes (18): audit_log, audit_log_time, backup_runs_new, user_permissions, users, journal_entries_period_locked, period_locks, period_locks_no_delete (+10 more)

### Community 51 - "Community 51"
Cohesion: 0.19
Nodes (15): _allocate_freight(), _check_items(), compute_allocations(), compute_line_taxes(), _legacy_payload_hash(), LineAllocation, LineTax, _payload_hash() (+7 more)

### Community 54 - "Community 54"
Cohesion: 0.22
Nodes (12): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+4 more)

### Community 56 - "Community 56"
Cohesion: 0.14
Nodes (5): AppearanceTab, AuditTab, SettingsPage, ShortcutsTab, _table()

### Community 58 - "Community 58"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 59 - "Community 59"
Cohesion: 0.21
Nodes (17): accounts, suppliers, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, opening_balance_lines_new (+9 more)

### Community 60 - "Community 60"
Cohesion: 0.18
Nodes (18): sale_returns, sale_returns_no_delete, sale_returns_no_update, sale_returns_sale, installment_return_adjustments, installment_return_adjustments_contract, installment_return_adjustments_no_delete, installment_return_adjustments_no_update (+10 more)

### Community 61 - "Community 61"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 62 - "Community 62"
Cohesion: 0.20
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 63 - "Community 63"
Cohesion: 0.21
Nodes (17): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+9 more)

### Community 64 - "Community 64"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 65 - "Community 65"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 66 - "Community 66"
Cohesion: 0.15
Nodes (10): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+2 more)

### Community 68 - "Community 68"
Cohesion: 0.14
Nodes (6): ask(), Confirm, _ContentFitFilter, info(), Message, SectionedFormModal

### Community 69 - "Community 69"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 70 - "Community 70"
Cohesion: 0.19
Nodes (14): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+6 more)

### Community 71 - "Community 71"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 73 - "Community 73"
Cohesion: 0.17
Nodes (3): _Receiver, run_async(), _Worker

### Community 74 - "Community 74"
Cohesion: 0.20
Nodes (8): allocate(), fmt(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 75 - "Community 75"
Cohesion: 0.16
Nodes (9): _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups(), _safe() (+1 more)

### Community 76 - "Community 76"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 79 - "Community 79"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 80 - "Community 80"
Cohesion: 0.16
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 81 - "Community 81"
Cohesion: 0.17
Nodes (3): _combo(), PurchaseVatDialog, SupplierVatFields

### Community 82 - "Community 82"
Cohesion: 0.13
Nodes (3): DocumentEditor, PurchaseReturnEditor, ReturnEditor

### Community 83 - "Community 83"
Cohesion: 0.18
Nodes (3): OpeningTab, RestoreConfirmDialog, Notice

### Community 85 - "Community 85"
Cohesion: 0.19
Nodes (5): field(), Field, ltr_edit(), PasswordEdit, ro_field()

### Community 86 - "Community 86"
Cohesion: 0.22
Nodes (9): main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark(), BackupRunner (+1 more)

### Community 87 - "Community 87"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 88 - "Community 88"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 89 - "Community 89"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 91 - "Community 91"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 92 - "Community 92"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 93 - "Community 93"
Cohesion: 0.15
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), menu_button(), primary_button()

### Community 96 - "Community 96"
Cohesion: 0.20
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 97 - "Community 97"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 98 - "Community 98"
Cohesion: 0.23
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 99 - "Community 99"
Cohesion: 0.21
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 101 - "Community 101"
Cohesion: 0.29
Nodes (5): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive()

### Community 102 - "Community 102"
Cohesion: 0.22
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 103 - "Community 103"
Cohesion: 0.29
Nodes (5): _collections_in(), DashboardView, get(), _period_start(), _sales_in()

### Community 104 - "Community 104"
Cohesion: 0.36
Nodes (10): active_opening_lines, opening_balance_lines, opening_balance_lines_customer, opening_balance_lines_no_delete, opening_balance_lines_no_update, opening_balance_lines_supplier, opening_balances, opening_balances_no_delete (+2 more)

### Community 105 - "Community 105"
Cohesion: 0.22
Nodes (3): _like(), lots(), summary()

### Community 111 - "Community 111"
Cohesion: 0.44
Nodes (8): _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), restore_file(), _settle_live_db(), _sidecars()

### Community 112 - "Community 112"
Cohesion: 0.24
Nodes (4): acquire(), release_all(), _try_lock(), _publish()

### Community 113 - "Community 113"
Cohesion: 0.20
Nodes (4): _ContainsCompleter, search_completer(), searchable_edit(), trail_icon()

### Community 117 - "Community 117"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 118 - "Community 118"
Cohesion: 0.42
Nodes (8): installment_payment_lines, installment_payment_lines_no_delete, installment_payment_lines_no_update, installment_payment_lines_row, installment_payments, installment_payments_contract, installment_payments_no_delete, installment_payments_no_update

### Community 126 - "Community 126"
Cohesion: 0.36
Nodes (4): cumulative(), Segment, segments(), unit_values()

### Community 127 - "Community 127"
Cohesion: 0.36
Nodes (4): Statement, statement(), StatementRow, unassigned()

### Community 128 - "Community 128"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 129 - "Community 129"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 130 - "Community 130"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 139 - "Community 139"
Cohesion: 0.33
Nodes (3): _selfcheck(), dispose(), wait_all()

### Community 140 - "Community 140"
Cohesion: 0.40
Nodes (5): app_meta, backup_runs, backup_runs_time, settings, backup_runs_time

### Community 141 - "Community 141"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 142 - "Community 142"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 145 - "Community 145"
Cohesion: 0.70
Nodes (4): interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 146 - "Community 146"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

### Community 147 - "Community 147"
Cohesion: 0.70
Nodes (4): customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer

### Community 148 - "Community 148"
Cohesion: 0.70
Nodes (4): bank_reconciliations, bank_reconciliations_no_delete, bank_reconciliations_no_update, bank_reconciliations_one_per_date

### Community 149 - "Community 149"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

### Community 150 - "Community 150"
Cohesion: 0.70
Nodes (4): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete

## Knowledge Gaps
- **84 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `MainWindow` connect `Community 5` to `Community 1`, `Community 4`, `Community 37`, `Community 135`, `Community 7`, `Community 9`, `Community 108`, `Community 47`, `Community 86`, `Community 22`, `Community 56`?**
  _High betweenness centrality (0.046) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.0655631288542681 - nodes in this community are weakly interconnected._
- **Why does `PosPage` connect `Community 1` to `Community 33`, `Community 34`, `Community 35`, `Community 5`, `Community 74`, `Community 44`, `Community 144`, `Community 83`, `Community 52`, `Community 84`, `Community 116`, `Community 24`?**
  _High betweenness centrality (0.044) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `Modal` (e.g. with `Notice` and `BackupTab`) actually correct?**
  _`Modal` has 2 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.06252587991718427 - nodes in this community are weakly interconnected._
- **Why does `PurchaseForm` connect `Community 31` to `Community 33`, `Community 34`, `Community 35`, `Community 72`, `Community 9`, `Community 74`, `Community 44`, `Community 144`, `Community 81`, `Community 51`, `Community 52`, `Community 84`, `Community 116`, `Community 83`, `Community 123`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._