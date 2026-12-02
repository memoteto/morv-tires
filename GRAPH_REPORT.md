# Graph Report - morv  (2026-12-02)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 4091 nodes · 8852 edges · 217 communities (123 shown, 94 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 536 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `5b786817`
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
- Community 33
- Community 34
- Community 35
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
- Community 136
- Community 137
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
- Community 163
- Community 164
- Community 165
- Community 166
- Community 167
- Community 168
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
- Community 180
- Community 181
- Community 182
- Community 183
- Community 184
- Community 185
- Community 186
- Community 187
- Community 189
- Community 190

## God Nodes (most connected - your core abstractions)
1. `PosPage` - 71 edges
2. `Modal` - 70 edges
3. `WhatsAppError` - 60 edges
4. `ListPage` - 53 edges
5. `PurchaseForm` - 47 edges
6. `MainWindow` - 47 edges
7. `users` - 47 edges
8. `RfqError` - 44 edges
9. `journal_entries` - 36 edges
10. `DateEdit` - 35 edges

## Surprising Connections (you probably didn't know these)
- `can_preview_statement()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_documents.py → core/whatsapp.py
- `flush_fields()` --indirect_call--> `pending()`  [INFERRED]
  ui/inventory_page.py → infra/db/migrator.py
- `ItemDialog` --uses--> `MoneyError`  [INFERRED]
  ui/inventory_page.py → core/money.py
- `SupplierReturnDialog` --uses--> `PurchaseReturnError`  [INFERRED]
  ui/defective_dialogs.py → infra/purchase_returns.py
- `ReversePurchaseReturnDialog` --uses--> `PurchaseReturnError`  [INFERRED]
  ui/purchase_return_dialogs.py → infra/purchase_returns.py

## Import Cycles
- None detected.

## Communities (217 total, 94 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (48): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+40 more)

### Community 1 - "Community 1"
Cohesion: 0.05
Nodes (25): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+17 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (25): _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation (+17 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (35): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+27 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (60): items, cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, purchase_lines, stock_lots, stock_lots_fixed (+52 more)

### Community 6 - "Community 6"
Cohesion: 0.05
Nodes (28): DotError, mfg_key(), parse_dot(), size_search_key(), mobile(), national_id(), suggest_item_code(), tire_size() (+20 more)

### Community 7 - "Community 7"
Cohesion: 0.05
Nodes (3): ListPage, fetch_rows(), PurchasesListPage

### Community 8 - "Community 8"
Cohesion: 0.05
Nodes (18): _clean(), create(), delete(), _duplicate(), get(), has_documents(), Supplier, SupplierError (+10 more)

### Community 9 - "Community 9"
Cohesion: 0.07
Nodes (55): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+47 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 11 - "Community 11"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 12 - "Community 12"
Cohesion: 0.08
Nodes (29): _account_ok(), add_partner(), close_and_hand_over(), _digest(), expense_accounts(), _key(), list_partners(), movement_info() (+21 more)

### Community 13 - "Community 13"
Cohesion: 0.07
Nodes (29): calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end(), _next_month() (+21 more)

### Community 14 - "Community 14"
Cohesion: 0.07
Nodes (5): opener_button(), ChartPoint, party_field(), phone_query(), placeholder()

### Community 15 - "Community 15"
Cohesion: 0.06
Nodes (6): _ElidedSummary, FoldableDetails, MultiPartySearch, PartyInfoStrip, PartyPopup, PartySearch

### Community 16 - "Community 16"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 17 - "Community 17"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 18 - "Community 18"
Cohesion: 0.09
Nodes (25): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+17 more)

### Community 19 - "Community 19"
Cohesion: 0.08
Nodes (42): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+34 more)

### Community 20 - "Community 20"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 21 - "Community 21"
Cohesion: 0.09
Nodes (25): account_statement(), _bp_text(), build(), credit_aging(), daily_sales(), expenses(), income(), installment_aging() (+17 more)

### Community 22 - "Community 22"
Cohesion: 0.07
Nodes (11): InterestRecognitionDialog, LotPriceDialog, ask(), Confirm, _ContentFitFilter, info(), Message, Modal (+3 more)

### Community 23 - "Community 23"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 24 - "Community 24"
Cohesion: 0.12
Nodes (30): _active_managers(), audit(), AuthError, change_own_password(), check_new_user(), _check_username(), configured_permission_limit(), configured_permissions() (+22 more)

### Community 25 - "Community 25"
Cohesion: 0.08
Nodes (37): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, partners, partners_no_delete (+29 more)

### Community 26 - "Community 26"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 28 - "Community 28"
Cohesion: 0.11
Nodes (23): new_recovery_key(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file(), matches(), new_keyring() (+15 more)

### Community 29 - "Community 29"
Cohesion: 0.09
Nodes (33): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+25 more)

### Community 30 - "Community 30"
Cohesion: 0.11
Nodes (34): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+26 more)

### Community 32 - "Community 32"
Cohesion: 0.10
Nodes (4): _cell_text(), ReportsPage, done(), _Rows

### Community 33 - "Community 33"
Cohesion: 0.12
Nodes (15): cancel(), _digest(), drifted(), gaps(), history(), _key(), latest(), program_balance() (+7 more)

### Community 34 - "Community 34"
Cohesion: 0.10
Nodes (3): DashboardPage, on_done(), LineChart

### Community 35 - "Community 35"
Cohesion: 0.15
Nodes (25): BackupInfo, BackupResult, _checked_device_dek(), copy_to_usb(), create_backup(), device_dek(), device_key_state(), health() (+17 more)

### Community 37 - "Community 37"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 38 - "Community 38"
Cohesion: 0.13
Nodes (7): fmt(), Discount, OrderDiscount, QuantityPrice, _combo(), QuoteDialog, TierDialog

### Community 39 - "Community 39"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 40 - "Community 40"
Cohesion: 0.12
Nodes (18): available_lots(), book_value(), check_picks(), _check_picks(), consume_layer(), consumption_lines(), has_column(), has_release() (+10 more)

### Community 42 - "Community 42"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 43 - "Community 43"
Cohesion: 0.09
Nodes (4): BackupStatus, snapshot(), post_invoice_with_payment(), PostedPurchase

### Community 45 - "Community 45"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 46 - "Community 46"
Cohesion: 0.12
Nodes (3): price_basket(), CompareDialog, CompareModel

### Community 47 - "Community 47"
Cohesion: 0.13
Nodes (22): audit_log, audit_log_time, backup_runs_new, user_permissions, users, customer_receipts, customer_receipts_no_delete, customer_receipts_no_update (+14 more)

### Community 48 - "Community 48"
Cohesion: 0.13
Nodes (16): build_plan(), compare_offers(), Issue, line_issues(), Need, _need_map(), Offer, offer_issues() (+8 more)

### Community 49 - "Community 49"
Cohesion: 0.15
Nodes (16): chat_url(), normalize_phone(), configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled() (+8 more)

### Community 50 - "Community 50"
Cohesion: 0.13
Nodes (13): account_choices(), _cell(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv(), _journal_groups() (+5 more)

### Community 51 - "Community 51"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 52 - "Community 52"
Cohesion: 0.10
Nodes (6): _AttachmentWhatsAppPreview, open_statement_whatsapp(), sale_attachment(), SaleWhatsAppPreview, _save_pdf(), StatementWhatsAppPreview

### Community 53 - "Community 53"
Cohesion: 0.13
Nodes (15): _cannot_open(), main(), do_logout(), do_restore(), _scheduled(), _scheduled_done(), show_login(), _mark() (+7 more)

### Community 54 - "Community 54"
Cohesion: 0.15
Nodes (23): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+15 more)

### Community 55 - "Community 55"
Cohesion: 0.22
Nodes (23): _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), invited_responses(), _items() (+15 more)

### Community 56 - "Community 56"
Cohesion: 0.11
Nodes (8): _count(), export_template(), ImportedQuote, _money(), read_quote(), _require(), _text(), BasketPrice

### Community 57 - "Community 57"
Cohesion: 0.15
Nodes (3): BackupTab, SecretDialog, ShowKeyDialog

### Community 58 - "Community 58"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 59 - "Community 59"
Cohesion: 0.15
Nodes (13): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), next_number_preview(), _payload_hash(), post_sale(), PostedSale (+5 more)

### Community 60 - "Community 60"
Cohesion: 0.13
Nodes (3): _extra_spec(), _ItemPopup, ItemSearch

### Community 61 - "Community 61"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 62 - "Community 62"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 63 - "Community 63"
Cohesion: 0.09
Nodes (5): DocumentEditor, PurchaseReturnEditor, QuantityEditor, ReceiveEditor, ReturnEditor

### Community 64 - "Community 64"
Cohesion: 0.16
Nodes (8): cleanup_abandoned_pdfs(), _preview_folder(), _private_directory(), _reparse(), _staging_root(), temporary_pdf(), icon(), svg_file()

### Community 66 - "Community 66"
Cohesion: 0.16
Nodes (4): ClassifyDialog, _SegmentForm, SupplierReturnDialog, ValueDialog

### Community 69 - "Community 69"
Cohesion: 0.11
Nodes (3): ReverseDialog, _RowsWithBalances, TreasuryPage

### Community 70 - "Community 70"
Cohesion: 0.18
Nodes (10): _apply_pragmas(), db_path(), _is_empty(), NestedTransaction, open_db(), open_reader(), read_app_id(), read_snapshot() (+2 more)

### Community 71 - "Community 71"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 72 - "Community 72"
Cohesion: 0.20
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 73 - "Community 73"
Cohesion: 0.13
Nodes (11): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+3 more)

### Community 74 - "Community 74"
Cohesion: 0.23
Nodes (11): day(), decode_line(), decode_terms(), encode(), integer(), period(), QuoteLine, QuoteTerms (+3 more)

### Community 75 - "Community 75"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 76 - "Community 76"
Cohesion: 0.17
Nodes (3): HistoryDialog, loaded(), document_detail()

### Community 77 - "Community 77"
Cohesion: 0.15
Nodes (4): _Receiver, run_async(), wait_all(), _Worker

### Community 78 - "Community 78"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 79 - "Community 79"
Cohesion: 0.19
Nodes (16): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+8 more)

### Community 80 - "Community 80"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 81 - "Community 81"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 82 - "Community 82"
Cohesion: 0.16
Nodes (4): AppearanceTab, AuditTab, ShortcutsTab, _table()

### Community 83 - "Community 83"
Cohesion: 0.21
Nodes (3): alert_notice(), alert_text(), AlertCenter

### Community 87 - "Community 87"
Cohesion: 0.18
Nodes (11): change_backup_password(), _keyring(), prepare_keyring(), regenerate_recovery_key(), relink_device(), _save_device_key(), setup_encryption(), store_keyring() (+3 more)

### Community 88 - "Community 88"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 89 - "Community 89"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 90 - "Community 90"
Cohesion: 0.19
Nodes (7): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), norm_ar(), scanner_fix()

### Community 91 - "Community 91"
Cohesion: 0.16
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 92 - "Community 92"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 96 - "Community 96"
Cohesion: 0.27
Nodes (11): BackupError, _discard(), _fsync(), _fsync_dir(), _has_users(), _keep_damaged(), _protect_restored_consents(), restore_file() (+3 more)

### Community 97 - "Community 97"
Cohesion: 0.20
Nodes (9): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+1 more)

### Community 99 - "Community 99"
Cohesion: 0.13
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 100 - "Community 100"
Cohesion: 0.20
Nodes (3): NewUserDialog, TempPasswordDialog, UsersTab

### Community 101 - "Community 101"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 102 - "Community 102"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 103 - "Community 103"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 104 - "Community 104"
Cohesion: 0.18
Nodes (4): acquire(), release_all(), _try_lock(), setup_logging()

### Community 105 - "Community 105"
Cohesion: 0.22
Nodes (8): account_balance(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry(), unbalanced_entries(), valid_date()

### Community 106 - "Community 106"
Cohesion: 0.19
Nodes (6): _basket(), convert(), Converted, _pieces(), receivable(), _share()

### Community 110 - "Community 110"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 111 - "Community 111"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 112 - "Community 112"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 113 - "Community 113"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 114 - "Community 114"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 115 - "Community 115"
Cohesion: 0.15
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), menu_button(), primary_button()

### Community 119 - "Community 119"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 120 - "Community 120"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 121 - "Community 121"
Cohesion: 0.24
Nodes (4): _money(), _qty(), RepairDialog, _today_edit()

### Community 122 - "Community 122"
Cohesion: 0.18
Nodes (3): CustomerDocumentsDialog, ReverseDepositDialog, ReverseReceiptDialog

### Community 127 - "Community 127"
Cohesion: 0.22
Nodes (4): parse_percent(), reserve_for(), ShareError, split()

### Community 128 - "Community 128"
Cohesion: 0.29
Nodes (5): _int(), purchase_line_split(), resolve_rate(), split_inclusive(), tax_on_exclusive()

### Community 129 - "Community 129"
Cohesion: 0.31
Nodes (9): defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range, defective_disposal_lines_segment, defective_disposals, defective_disposals_immutable, defective_disposals_no_delete (+1 more)

### Community 130 - "Community 130"
Cohesion: 0.24
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 131 - "Community 131"
Cohesion: 0.25
Nodes (5): load(), reminder_context(), reminder_phone(), require_communication(), save()

### Community 133 - "Community 133"
Cohesion: 0.20
Nodes (5): _ContainsCompleter, ltr_edit(), search_completer(), searchable_edit(), trail_icon()

### Community 138 - "Community 138"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 139 - "Community 139"
Cohesion: 0.38
Nodes (7): _day(), prepare_reminder_preview(), _recipient(), reminder_recipient(), ReminderPreview, ReminderRecipient, ReminderRow

### Community 144 - "Community 144"
Cohesion: 0.33
Nodes (5): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units()

### Community 145 - "Community 145"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 154 - "Community 154"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 155 - "Community 155"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 156 - "Community 156"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 157 - "Community 157"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 158 - "Community 158"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 162 - "Community 162"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 163 - "Community 163"
Cohesion: 0.38
Nodes (3): is_complete(), run_first_setup(), SetupError

### Community 164 - "Community 164"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 169 - "Community 169"
Cohesion: 0.48
Nodes (3): field(), Field, ro_field()

### Community 170 - "Community 170"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 174 - "Community 174"
Cohesion: 0.70
Nodes (4): safe_counts, safe_counts_no_delete, safe_counts_no_update, safe_counts_one_per_date

### Community 175 - "Community 175"
Cohesion: 0.60
Nodes (4): journal_entries_period_locked, period_locks, period_locks_no_delete, period_locks_no_update

## Knowledge Gaps
- **94 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Modal` connect `Community 22` to `Community 0`, `Community 1`, `Community 134`, `Community 8`, `Community 136`, `Community 11`, `Community 12`, `Community 142`, `Community 147`, `Community 148`, `Community 149`, `Community 150`, `Community 153`, `Community 33`, `Community 161`, `Community 167`, `Community 180`, `Community 52`, `Community 181`, `Community 185`, `Community 186`, `Community 57`, `Community 189`, `Community 66`, `Community 67`, `Community 69`, `Community 76`, `Community 83`, `Community 94`, `Community 98`, `Community 100`, `Community 122`, `Community 125`?**
  _High betweenness centrality (0.038) - this node is a cross-community bridge._
- **Are the 14 inferred relationships involving `PosPage` (e.g. with `MoneyError` and `SaleError`) actually correct?**
  _`PosPage` has 14 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.06293285155073773 - nodes in this community are weakly interconnected._
- **Why does `PurchaseForm` connect `Community 2` to `Community 36`, `Community 68`, `Community 8`, `Community 168`, `Community 107`, `Community 12`, `Community 141`, `Community 173`, `Community 15`, `Community 143`, `Community 116`, `Community 90`, `Community 60`, `Community 125`?**
  _High betweenness centrality (0.030) - this node is a cross-community bridge._
- **Are the 3 inferred relationships involving `Modal` (e.g. with `Notice` and `RfqPage`) actually correct?**
  _`Modal` has 3 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05086071987480438 - nodes in this community are weakly interconnected._
- **Why does `SetupWizard` connect `Community 44` to `Community 125`, `Community 36`, `Community 53`, `Community 142`?**
  _High betweenness centrality (0.025) - this node is a cross-community bridge._