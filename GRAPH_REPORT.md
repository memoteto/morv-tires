# Graph Report - morv  (2026-12-01)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 3889 nodes · 8352 edges · 229 communities (125 shown, 104 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 469 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `343608e9`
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
- Community 136
- Community 137
- Community 138
- Community 139
- Community 140
- Community 141
- Community 142
- Community 143
- Community 144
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
- Community 163
- Community 164
- Community 165
- Community 166
- Community 167
- Community 169
- Community 170
- Community 171
- Community 172
- Community 173
- Community 174
- Community 175
- Community 176
- Community 177
- Community 178
- Community 179
- Community 181
- Community 182
- Community 183
- Community 184
- Community 185
- Community 186
- Community 187
- Community 188
- Community 189
- Community 190
- Community 191
- Community 192
- Community 193
- Community 194
- Community 195
- Community 196
- Community 197
- Community 198
- Community 199
- Community 200
- Community 201

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 71 edges
2. `Modal` - 67 edges
3. `ListPage` - 53 edges
4. `MainWindow` - 47 edges
5. `PurchaseForm` - 44 edges
6. `users` - 44 edges
7. `WhatsAppError` - 37 edges
8. `journal_entries` - 36 edges
9. `MoneyError` - 34 edges
10. `Table` - 33 edges

## Surprising Connections (you probably didn't know these)
- `flush_fields()` --indirect_call--> `pending()`  [INFERRED]
  ui/inventory_page.py → infra/db/migrator.py
- `ItemDialog` --uses--> `MoneyError`  [INFERRED]
  ui/inventory_page.py → core/money.py
- `main()` --uses--> `LoginDialog`  [INFERRED]
  app/main.py → ui/login.py
- `show_login()` --calls--> `LoginDialog`  [INFERRED]
  app/main.py → ui/login.py
- `main()` --uses--> `MigrationError`  [INFERRED]
  app/main.py → infra/db/migrator.py

## Import Cycles
- None detected.

## Communities (229 total, 104 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.07
Nodes (46): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+38 more)

### Community 1 - "Community 1"
Cohesion: 0.05
Nodes (25): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+17 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (3): ListPage, fetch_rows(), SalesPage

### Community 3 - "Community 3"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (5): NotificationBell, _button(), SessionPanel, StatusLed, MainWindow

### Community 5 - "Community 5"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 6 - "Community 6"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 7 - "Community 7"
Cohesion: 0.09
Nodes (28): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+20 more)

### Community 8 - "Community 8"
Cohesion: 0.06
Nodes (45): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, stock_lots, stock_lots_fixed, stock_lots_item, stock_lots_no_delete (+37 more)

### Community 9 - "Community 9"
Cohesion: 0.10
Nodes (33): is_complete(), run_first_setup(), SetupError, _active_managers(), audit(), AuthError, change_own_password(), check_new_user() (+25 more)

### Community 10 - "Community 10"
Cohesion: 0.09
Nodes (46): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+38 more)

### Community 11 - "Community 11"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 12 - "Community 12"
Cohesion: 0.09
Nodes (25): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+17 more)

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 14 - "Community 14"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 15 - "Community 15"
Cohesion: 0.09
Nodes (25): account_statement(), _bp_text(), build(), credit_aging(), daily_sales(), expenses(), income(), installment_aging() (+17 more)

### Community 16 - "Community 16"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 17 - "Community 17"
Cohesion: 0.09
Nodes (39): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+31 more)

### Community 18 - "Community 18"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 22 - "Community 22"
Cohesion: 0.10
Nodes (36): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+28 more)

### Community 23 - "Community 23"
Cohesion: 0.11
Nodes (32): accounts, suppliers, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, bank_reconciliations (+24 more)

### Community 24 - "Community 24"
Cohesion: 0.10
Nodes (12): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+4 more)

### Community 25 - "Community 25"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 26 - "Community 26"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 27 - "Community 27"
Cohesion: 0.10
Nodes (3): DashboardPage, on_done(), LineChart

### Community 28 - "Community 28"
Cohesion: 0.09
Nodes (8): InterestRecognitionDialog, ask(), Confirm, info(), Message, Modal, SectionedFormModal, NewUserDialog

### Community 29 - "Community 29"
Cohesion: 0.10
Nodes (5): BasketPrice, price_basket(), CompareDialog, CompareModel, Row

### Community 30 - "Community 30"
Cohesion: 0.13
Nodes (8): fmt(), decode_terms(), Discount, OrderDiscount, QuoteTerms, _combo(), QuoteDialog, TierDialog

### Community 32 - "Community 32"
Cohesion: 0.17
Nodes (24): BackupInfo, BackupResult, _checked_device_dek(), copy_to_usb(), create_backup(), device_dek(), device_key_state(), health() (+16 more)

### Community 33 - "Community 33"
Cohesion: 0.13
Nodes (16): applied_deposits(), cash_refunded(), collected_unrefunded(), customer_balance(), deposit_balance(), _digest(), history(), _key() (+8 more)

### Community 34 - "Community 34"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 35 - "Community 35"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 37 - "Community 37"
Cohesion: 0.14
Nodes (18): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+10 more)

### Community 38 - "Community 38"
Cohesion: 0.12
Nodes (4): BackupTab, RestoreConfirmDialog, SecretDialog, ShowKeyDialog

### Community 39 - "Community 39"
Cohesion: 0.23
Nodes (24): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), invited_responses() (+16 more)

### Community 40 - "Community 40"
Cohesion: 0.13
Nodes (16): build_plan(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer, offer_issues() (+8 more)

### Community 41 - "Community 41"
Cohesion: 0.13
Nodes (13): account_choices(), _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups() (+5 more)

### Community 42 - "Community 42"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 45 - "Community 45"
Cohesion: 0.13
Nodes (23): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, item_attrs, item_attrs_key_value, item_fields, items, items_kind (+15 more)

### Community 46 - "Community 46"
Cohesion: 0.21
Nodes (19): apply_card(), card_state(), _card_state(), check_card(), _check_recipient(), Consent, grant(), _insert_grant() (+11 more)

### Community 47 - "Community 47"
Cohesion: 0.12
Nodes (19): app_meta, backup_runs, backup_runs_time, settings, audit_log, audit_log_time, backup_runs_new, backup_runs_time (+11 more)

### Community 48 - "Community 48"
Cohesion: 0.16
Nodes (22): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+14 more)

### Community 49 - "Community 49"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 50 - "Community 50"
Cohesion: 0.15
Nodes (13): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), next_number_preview(), _payload_hash(), post_sale(), PostedSale (+5 more)

### Community 51 - "Community 51"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 52 - "Community 52"
Cohesion: 0.14
Nodes (10): add_table(), details(), is_atomic_value(), metrics(), note(), records(), section(), _summary_cell_text() (+2 more)

### Community 53 - "Community 53"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 54 - "Community 54"
Cohesion: 0.12
Nodes (9): parse_percent(), reserve_for(), ShareError, split(), _int(), purchase_line_split(), resolve_rate(), split_inclusive() (+1 more)

### Community 55 - "Community 55"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 56 - "Community 56"
Cohesion: 0.11
Nodes (12): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+4 more)

### Community 57 - "Community 57"
Cohesion: 0.14
Nodes (12): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+4 more)

### Community 58 - "Community 58"
Cohesion: 0.20
Nodes (12): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+4 more)

### Community 59 - "Community 59"
Cohesion: 0.19
Nodes (15): _allocate_freight(), _check_items(), compute_allocations(), compute_line_taxes(), _legacy_payload_hash(), LineAllocation, LineTax, _payload_hash() (+7 more)

### Community 61 - "Community 61"
Cohesion: 0.11
Nodes (3): ReverseDialog, _RowsWithBalances, TreasuryPage

### Community 62 - "Community 62"
Cohesion: 0.12
Nodes (6): PostedReversal, ReversalError, reverse(), reversible(), prepare_sale_preview(), SalePreview

### Community 64 - "Community 64"
Cohesion: 0.18
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 65 - "Community 65"
Cohesion: 0.15
Nodes (18): customers, customers_name_norm, customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer, customer_deposits, customer_deposits_no_delete (+10 more)

### Community 66 - "Community 66"
Cohesion: 0.13
Nodes (3): DepositDialog, ReceiptDialog, DateEdit

### Community 67 - "Community 67"
Cohesion: 0.13
Nodes (3): ButtonHighlight, ControlFeedback, install()

### Community 69 - "Community 69"
Cohesion: 0.20
Nodes (14): configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled(), require_reminder_consent(), validate_config() (+6 more)

### Community 70 - "Community 70"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 71 - "Community 71"
Cohesion: 0.20
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 72 - "Community 72"
Cohesion: 0.12
Nodes (3): temporary_pdf(), icon(), svg_file()

### Community 73 - "Community 73"
Cohesion: 0.11
Nodes (4): DocumentEditor, PurchaseReturnEditor, QuantityEditor, ReturnEditor

### Community 74 - "Community 74"
Cohesion: 0.15
Nodes (5): AdaptiveCards, AppearanceTab, AuditTab, ShortcutsTab, _table()

### Community 75 - "Community 75"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 76 - "Community 76"
Cohesion: 0.16
Nodes (9): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+1 more)

### Community 77 - "Community 77"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 78 - "Community 78"
Cohesion: 0.21
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 79 - "Community 79"
Cohesion: 0.11
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), InvoiceTotal, menu_button(), primary_button()

### Community 80 - "Community 80"
Cohesion: 0.21
Nodes (3): alert_notice(), alert_text(), AlertCenter

### Community 84 - "Community 84"
Cohesion: 0.21
Nodes (15): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+7 more)

### Community 85 - "Community 85"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 86 - "Community 86"
Cohesion: 0.18
Nodes (4): ClassifyDialog, _money(), _SegmentForm, ValueDialog

### Community 88 - "Community 88"
Cohesion: 0.17
Nodes (3): _Receiver, run_async(), _Worker

### Community 89 - "Community 89"
Cohesion: 0.21
Nodes (9): _b64(), _derive(), fingerprint(), matches(), new_keyring(), rewrap_password(), rewrap_recovery(), with_fingerprint() (+1 more)

### Community 90 - "Community 90"
Cohesion: 0.18
Nodes (5): hash_password(), new_recovery_key(), verify_password(), _hash_file(), seal()

### Community 91 - "Community 91"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 92 - "Community 92"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 95 - "Community 95"
Cohesion: 0.23
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 96 - "Community 96"
Cohesion: 0.21
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 97 - "Community 97"
Cohesion: 0.25
Nodes (9): day(), decode_line(), encode(), integer(), period(), QuantityPrice, QuoteLine, RequestLine (+1 more)

### Community 99 - "Community 99"
Cohesion: 0.13
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 102 - "Community 102"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 103 - "Community 103"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 104 - "Community 104"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 105 - "Community 105"
Cohesion: 0.25
Nodes (10): _check_ring(), _open_body(), open_vault(), opens_with(), read_header(), _read_header(), _unb64(), unlock() (+2 more)

### Community 106 - "Community 106"
Cohesion: 0.15
Nodes (5): _selfcheck(), ChangePasswordDialog, LoginDialog, dispose(), wait_all()

### Community 107 - "Community 107"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 108 - "Community 108"
Cohesion: 0.28
Nodes (10): _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), restore_file(), _settle_live_db(), _sidecars() (+2 more)

### Community 109 - "Community 109"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 110 - "Community 110"
Cohesion: 0.29
Nodes (12): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+4 more)

### Community 111 - "Community 111"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 112 - "Community 112"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 113 - "Community 113"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 120 - "Community 120"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 121 - "Community 121"
Cohesion: 0.20
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 122 - "Community 122"
Cohesion: 0.26
Nodes (9): BackupError, change_backup_password(), _keyring(), prepare_keyring(), regenerate_recovery_key(), relink_device(), _save_device_key(), setup_encryption() (+1 more)

### Community 123 - "Community 123"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 126 - "Community 126"
Cohesion: 0.18
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 130 - "Community 130"
Cohesion: 0.20
Nodes (3): _combo(), PurchaseVatDialog, SupplierVatFields

### Community 133 - "Community 133"
Cohesion: 0.24
Nodes (3): size_search_key(), chat_url(), normalize_phone()

### Community 134 - "Community 134"
Cohesion: 0.24
Nodes (5): mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 135 - "Community 135"
Cohesion: 0.29
Nodes (5): _collections_in(), DashboardView, get(), _period_start(), _sales_in()

### Community 136 - "Community 136"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 137 - "Community 137"
Cohesion: 0.20
Nodes (5): _ContainsCompleter, ltr_edit(), search_completer(), searchable_edit(), trail_icon()

### Community 138 - "Community 138"
Cohesion: 0.29
Nodes (7): apply(), available_fonts(), colors(), load_bundled_fonts(), palette(), pick_font(), qss()

### Community 140 - "Community 140"
Cohesion: 0.18
Nodes (3): QuickPartyDialog, QuickCustomerDialog, _NewSupplierDialog

### Community 148 - "Community 148"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 149 - "Community 149"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 150 - "Community 150"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 152 - "Community 152"
Cohesion: 0.28
Nodes (3): _qty(), RepairDialog, _today_edit()

### Community 159 - "Community 159"
Cohesion: 0.36
Nodes (4): Statement, statement(), StatementRow, unassigned()

### Community 160 - "Community 160"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 161 - "Community 161"
Cohesion: 0.32
Nodes (3): acquire(), release_all(), _try_lock()

### Community 162 - "Community 162"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 163 - "Community 163"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 164 - "Community 164"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 173 - "Community 173"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 174 - "Community 174"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 175 - "Community 175"
Cohesion: 0.38
Nodes (3): load(), reminder_phone(), save()

### Community 181 - "Community 181"
Cohesion: 0.48
Nodes (3): field(), Field, ro_field()

### Community 183 - "Community 183"
Cohesion: 0.47
Nodes (3): DotError, mfg_key(), parse_dot()

### Community 184 - "Community 184"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 188 - "Community 188"
Cohesion: 0.70
Nodes (4): inventory_revaluation_close_only, inventory_revaluation_no_delete, inventory_revaluation_open, inventory_revaluation_requests

## Knowledge Gaps
- **104 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `MainWindow` connect `Community 4` to `Community 1`, `Community 2`, `Community 68`, `Community 5`, `Community 169`, `Community 43`, `Community 80`, `Community 176`, `Community 119`, `Community 24`, `Community 57`, `Community 27`, `Community 61`, `Community 25`?**
  _High betweenness centrality (0.043) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.06630211893369788 - nodes in this community are weakly interconnected._
- **Why does `Modal` connect `Community 28` to `Community 0`, `Community 1`, `Community 129`, `Community 130`, `Community 5`, `Community 7`, `Community 140`, `Community 143`, `Community 21`, `Community 151`, `Community 153`, `Community 154`, `Community 155`, `Community 156`, `Community 26`, `Community 158`, `Community 165`, `Community 38`, `Community 171`, `Community 61`, `Community 192`, `Community 66`, `Community 194`, `Community 195`, `Community 199`, `Community 201`, `Community 80`, `Community 86`, `Community 87`, `Community 94`, `Community 100`, `Community 106`, `Community 116`, `Community 126`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Are the 3 inferred relationships involving `Modal` (e.g. with `Notice` and `RfqPage`) actually correct?**
  _`Modal` has 3 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05086071987480438 - nodes in this community are weakly interconnected._
- **Why does `Notice` connect `Community 129` to `Community 128`, `Community 68`, `Community 5`, `Community 38`, `Community 36`, `Community 106`, `Community 170`, `Community 44`, `Community 80`, `Community 177`, `Community 82`, `Community 117`, `Community 56`, `Community 28`, `Community 125`, `Community 94`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._