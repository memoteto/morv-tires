# Graph Report - morv  (2026-11-28)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 2836 nodes · 6007 edges · 155 communities (88 shown, 67 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 266 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `9119d005`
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
- Community 25
- Community 26
- Community 27
- Community 28
- Community 29
- Community 30
- Community 31
- Community 32
- Community 34
- Community 35
- Community 36
- Community 37
- Community 38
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
- Community 71
- Community 72
- Community 73
- Community 74
- Community 75
- Community 76
- Community 77
- Community 78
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
- Community 124
- Community 125
- Community 127
- Community 128
- Community 129
- Community 130
- Community 131
- Community 133
- Community 135

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 63 edges
2. `Modal` - 60 edges
3. `ListPage` - 48 edges
4. `PurchaseForm` - 44 edges
5. `MainWindow` - 38 edges
6. `users` - 34 edges
7. `journal_entries` - 33 edges
8. `SetupWizard` - 32 edges
9. `MoneyError` - 30 edges
10. `DateEdit` - 28 edges

## Surprising Connections (you probably didn't know these)
- `post_sale()` --uses--> `Payment`  [INFERRED]
  infra/sales.py → core/sales_rules.py
- `PosPage` --uses--> `MoneyError`  [INFERRED]
  ui/pos_page.py → core/money.py
- `PosPage` --uses--> `SaleError`  [INFERRED]
  ui/pos_page.py → infra/sales.py
- `CustomerStatementDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customer_statement_dialog.py → core/money.py
- `CustomerDialog` --uses--> `MoneyError`  [INFERRED]
  ui/customers_page.py → core/money.py

## Import Cycles
- None detected.

## Communities (155 total, 67 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.05
Nodes (4): SaleLineIn, _ElidedSummary, FoldableDetails, PosPage

### Community 1 - "Community 1"
Cohesion: 0.05
Nodes (64): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete (+56 more)

### Community 2 - "Community 2"
Cohesion: 0.05
Nodes (24): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+16 more)

### Community 3 - "Community 3"
Cohesion: 0.07
Nodes (34): account_choices(), account_statement(), _aligned(), _bp_text(), build(), _cell(), collections(), credit_aging() (+26 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (25): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+17 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (6): ListPage, fetch_rows(), _summary_cell_text(), SummaryAdaptiveTable, SummaryDetailRow, TupleModel

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (31): hash_password(), new_recovery_key(), verify_password(), _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek() (+23 more)

### Community 7 - "Community 7"
Cohesion: 0.06
Nodes (9): QuickPartyDialog, QuickCustomerDialog, _combo(), PurchaseVatDialog, SupplierVatFields, _amount_or_percent_row(), _NewSupplierDialog, PurchaseForm (+1 more)

### Community 8 - "Community 8"
Cohesion: 0.09
Nodes (44): BackupError, BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), device_dek() (+36 more)

### Community 9 - "Community 9"
Cohesion: 0.05
Nodes (4): PurchasesListPage, PurchasesPage, SalesPage, MainWindow

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (26): allocate(), fmt(), MoneyError, parse_money(), percent_of(), to_latin(), _int(), purchase_line_split() (+18 more)

### Community 12 - "Community 12"
Cohesion: 0.07
Nodes (25): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+17 more)

### Community 13 - "Community 13"
Cohesion: 0.07
Nodes (21): _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total(), preview_return() (+13 more)

### Community 14 - "Community 14"
Cohesion: 0.06
Nodes (16): _check_installment_vat(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _payload_hash(), post_return(), PostedReturn, preview_installment_refund() (+8 more)

### Community 15 - "Community 15"
Cohesion: 0.10
Nodes (33): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), AuthError, change_own_password(), check_new_user() (+25 more)

### Community 16 - "Community 16"
Cohesion: 0.08
Nodes (44): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+36 more)

### Community 17 - "Community 17"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 18 - "Community 18"
Cohesion: 0.08
Nodes (19): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date() (+11 more)

### Community 19 - "Community 19"
Cohesion: 0.11
Nodes (22): AdjustLine, _digest(), _entry_lines(), _gain_cost(), history(), _new_header(), post_adjustment(), PostedAdjustment (+14 more)

### Community 21 - "Community 21"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 22 - "Community 22"
Cohesion: 0.10
Nodes (17): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+9 more)

### Community 23 - "Community 23"
Cohesion: 0.11
Nodes (3): _cell_text(), ReportsPage, _Rows

### Community 24 - "Community 24"
Cohesion: 0.14
Nodes (16): applied_deposits(), cash_refunded(), collected_unrefunded(), customer_balance(), deposit_balance(), _digest(), history(), _key() (+8 more)

### Community 25 - "Community 25"
Cohesion: 0.12
Nodes (13): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+5 more)

### Community 27 - "Community 27"
Cohesion: 0.25
Nodes (22): _band(), body_html(), _contact_bar(), Document, document_html(), footer_html(), _gap(), _has_vat_lines() (+14 more)

### Community 28 - "Community 28"
Cohesion: 0.15
Nodes (15): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+7 more)

### Community 29 - "Community 29"
Cohesion: 0.15
Nodes (17): _allocate_freight(), _check_items(), compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation, LineTax (+9 more)

### Community 30 - "Community 30"
Cohesion: 0.13
Nodes (3): PartyInfoStrip, PartyPopup, PartySearch

### Community 31 - "Community 31"
Cohesion: 0.14
Nodes (23): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+15 more)

### Community 32 - "Community 32"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 35 - "Community 35"
Cohesion: 0.12
Nodes (13): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+5 more)

### Community 36 - "Community 36"
Cohesion: 0.14
Nodes (24): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+16 more)

### Community 37 - "Community 37"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 38 - "Community 38"
Cohesion: 0.15
Nodes (13): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), next_number_preview(), _payload_hash(), post_sale(), PostedSale (+5 more)

### Community 40 - "Community 40"
Cohesion: 0.08
Nodes (3): icon(), party_field(), phone_query()

### Community 41 - "Community 41"
Cohesion: 0.11
Nodes (13): content_px(), _layout(), _load_images(), _page_documents(), page_layout(), paint(), preview_image(), preview_page_count() (+5 more)

### Community 42 - "Community 42"
Cohesion: 0.09
Nodes (5): InterestRecognitionDialog, Modal, ReverseOpeningDialog, ReceiptDialog, ReverseDialog

### Community 43 - "Community 43"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 44 - "Community 44"
Cohesion: 0.10
Nodes (3): DocumentEditor, PurchaseReturnEditor, ReturnEditor

### Community 46 - "Community 46"
Cohesion: 0.14
Nodes (5): AppearanceTab, AuditTab, SettingsPage, ShortcutsTab, _table()

### Community 48 - "Community 48"
Cohesion: 0.18
Nodes (9): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), transaction() (+1 more)

### Community 49 - "Community 49"
Cohesion: 0.16
Nodes (17): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, suppliers, partners (+9 more)

### Community 51 - "Community 51"
Cohesion: 0.17
Nodes (17): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+9 more)

### Community 52 - "Community 52"
Cohesion: 0.18
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 53 - "Community 53"
Cohesion: 0.15
Nodes (6): printer_for(), PrintError, PrintPreview, sale_document(), send(), shape_for()

### Community 54 - "Community 54"
Cohesion: 0.13
Nodes (9): ask(), chip(), confirm_discard_invoice(), form(), kbd(), kpi_tile(), muted(), muted_icon() (+1 more)

### Community 55 - "Community 55"
Cohesion: 0.19
Nodes (9): collect_payment(), ContractError, Guarantor, _hash(), post_contract(), PostedContract, PostedPayment, remaining_rows() (+1 more)

### Community 56 - "Community 56"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 58 - "Community 58"
Cohesion: 0.13
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 59 - "Community 59"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 60 - "Community 60"
Cohesion: 0.21
Nodes (9): book_value(), _check_picks(), issue(), issue_in_tx(), IssueResult, _lots(), reconcile(), StockError (+1 more)

### Community 61 - "Community 61"
Cohesion: 0.24
Nodes (9): cancel_count(), count_safe(), Counted, days_since_count(), _digest(), gap(), latest_count(), _lines() (+1 more)

### Community 62 - "Community 62"
Cohesion: 0.12
Nodes (7): action_row(), danger_button(), deferred_button(), icon_button(), InvoiceTotal, menu_button(), primary_button()

### Community 63 - "Community 63"
Cohesion: 0.17
Nodes (3): _Receiver, run_async(), _Worker

### Community 64 - "Community 64"
Cohesion: 0.19
Nodes (13): audit_log, audit_log_time, backup_runs_new, user_permissions, users, safe_counts, safe_counts_no_delete, safe_counts_no_update (+5 more)

### Community 65 - "Community 65"
Cohesion: 0.23
Nodes (14): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+6 more)

### Community 68 - "Community 68"
Cohesion: 0.13
Nodes (4): NewUserDialog, RestoreConfirmDialog, TempPasswordDialog, PasswordEdit

### Community 69 - "Community 69"
Cohesion: 0.20
Nodes (6): _digest(), _payment_hash(), PostedReversal, ReversalError, reverse(), reversible()

### Community 70 - "Community 70"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 71 - "Community 71"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 72 - "Community 72"
Cohesion: 0.19
Nodes (5): size_search_key(), suggest_item_code(), export_pdf(), _rich(), table_html()

### Community 73 - "Community 73"
Cohesion: 0.33
Nodes (9): Alert, _collections_in(), DashboardView, _due_alerts(), get(), _old_dot_alert(), _period_start(), _safe_alert() (+1 more)

### Community 75 - "Community 75"
Cohesion: 0.28
Nodes (12): installment_return_adjustments, installment_return_adjustments_contract, installment_return_adjustments_no_delete, installment_return_adjustments_no_update, installment_return_allocations, installment_return_allocations_no_delete, installment_return_allocations_no_update, installment_return_allocations_row (+4 more)

### Community 76 - "Community 76"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 77 - "Community 77"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 78 - "Community 78"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 81 - "Community 81"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 82 - "Community 82"
Cohesion: 0.18
Nodes (5): _ContainsCompleter, ltr_edit(), search_completer(), searchable_edit(), trail_icon()

### Community 84 - "Community 84"
Cohesion: 0.21
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 86 - "Community 86"
Cohesion: 0.29
Nodes (7): apply(), available_fonts(), colors(), load_bundled_fonts(), palette(), pick_font(), qss()

### Community 89 - "Community 89"
Cohesion: 0.27
Nodes (4): mobile(), national_id(), tire_size(), ValidationError

### Community 92 - "Community 92"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 93 - "Community 93"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 97 - "Community 97"
Cohesion: 0.36
Nodes (4): Statement, statement(), StatementRow, unassigned()

### Community 99 - "Community 99"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 100 - "Community 100"
Cohesion: 0.32
Nodes (3): acquire(), release_all(), _try_lock()

### Community 101 - "Community 101"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 102 - "Community 102"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 103 - "Community 103"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 107 - "Community 107"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 112 - "Community 112"
Cohesion: 0.38
Nodes (4): field(), field_label(), kv_row(), ro_field()

### Community 113 - "Community 113"
Cohesion: 0.47
Nodes (3): DotError, mfg_key(), parse_dot()

### Community 114 - "Community 114"
Cohesion: 0.33
Nodes (3): allocate(), check_payments(), SaleRuleError

### Community 115 - "Community 115"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 119 - "Community 119"
Cohesion: 0.47
Nodes (4): ask(), Confirm, info(), Message

### Community 120 - "Community 120"
Cohesion: 0.70
Nodes (4): customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer

### Community 124 - "Community 124"
Cohesion: 0.40
Nodes (3): _hold_order(), _keep_spaces(), _shell()

## Knowledge Gaps
- **67 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `PosPage` connect `Community 0` to `Community 38`, `Community 9`, `Community 11`, `Community 43`, `Community 45`, `Community 109`, `Community 80`, `Community 50`, `Community 83`, `Community 62`, `Community 91`, `Community 30`?**
  _High betweenness centrality (0.063) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.05257312106627175 - nodes in this community are weakly interconnected._
- **Why does `PurchaseForm` connect `Community 7` to `Community 0`, `Community 9`, `Community 74`, `Community 11`, `Community 43`, `Community 45`, `Community 109`, `Community 80`, `Community 50`, `Community 83`, `Community 62`, `Community 91`, `Community 29`, `Community 30`?**
  _High betweenness centrality (0.053) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `Modal` (e.g. with `Notice` and `BackupTab`) actually correct?**
  _`Modal` has 2 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05134575569358178 - nodes in this community are weakly interconnected._
- **Why does `Modal` connect `Community 42` to `Community 128`, `Community 129`, `Community 2`, `Community 130`, `Community 4`, `Community 7`, `Community 10`, `Community 11`, `Community 12`, `Community 14`, `Community 17`, `Community 18`, `Community 19`, `Community 21`, `Community 25`, `Community 47`, `Community 53`, `Community 67`, `Community 68`, `Community 84`, `Community 94`, `Community 96`, `Community 106`, `Community 109`, `Community 119`, `Community 123`, `Community 125`, `Community 127`?**
  _High betweenness centrality (0.044) - this node is a cross-community bridge._