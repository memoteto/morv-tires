# Graph Report - morv  (2026-12-08)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 5961 nodes · 13357 edges · 344 communities (193 shown, 151 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 951 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `724a4ae4`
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
- Community 202
- Community 203
- Community 204
- Community 205
- Community 206
- Community 207
- Community 208
- Community 209
- Community 210
- Community 211
- Community 212
- Community 213
- Community 214
- Community 215
- Community 216
- Community 217
- Community 218
- Community 219
- Community 220
- Community 221
- Community 222
- Community 223
- Community 224
- Community 225
- Community 226
- Community 227
- Community 228
- Community 229
- Community 230
- Community 231
- Community 232
- Community 233
- Community 234
- Community 235
- Community 236
- Community 237
- Community 238
- Community 240
- Community 241
- Community 242
- Community 243
- Community 244
- Community 245
- Community 246
- Community 247
- Community 248
- Community 249
- Community 250
- Community 251
- Community 252
- Community 253
- Community 254
- Community 255
- Community 256
- Community 257
- Community 258
- Community 259
- Community 260
- Community 261
- Community 262
- Community 264
- Community 265
- Community 266
- Community 267
- Community 268
- Community 269
- Community 270
- Community 271
- Community 272
- Community 273
- Community 274
- Community 275
- Community 276
- Community 277
- Community 278
- Community 279
- Community 280
- Community 281
- Community 282
- Community 283
- Community 284
- Community 285
- Community 286
- Community 287
- Community 288
- Community 289
- Community 290
- Community 291
- Community 292
- Community 293
- Community 295
- Community 296
- Community 297
- Community 299
- Community 300
- Community 301
- Community 302
- Community 303
- Community 304
- Community 305
- Community 307
- Community 310
- Community 311

## God Nodes (most connected - your core abstractions)
1. `WhatsAppError` - 106 edges
2. `Modal` - 98 edges
3. `PosPage` - 84 edges
4. `RfqError` - 73 edges
5. `Table` - 64 edges
6. `ListPage` - 62 edges
7. `users` - 62 edges
8. `RfqPage` - 60 edges
9. `WorkspaceEditor` - 58 edges
10. `MainWindow` - 54 edges

## Surprising Connections (you probably didn't know these)
- `read_terms()` --uses--> `Discount`  [INFERRED]
  ui/rfq_fields.py → core/rfq.py
- `can_preview_statement()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_documents.py → core/whatsapp.py
- `handoff()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_history.py → core/whatsapp.py
- `last_reminder_text()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_history.py → core/whatsapp.py
- `flush_fields()` --indirect_call--> `pending()`  [INFERRED]
  ui/inventory_page.py → infra/db/migrator.py

## Import Cycles
- None detected.

## Communities (344 total, 151 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (51): _band(), body_html(), _contact_bar(), content_px(), Document, document_html(), footer_html(), _gap() (+43 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (33): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+25 more)

### Community 4 - "Community 4"
Cohesion: 0.06
Nodes (29): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+21 more)

### Community 5 - "Community 5"
Cohesion: 0.06
Nodes (56): items, cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, purchase_lines, stock_lots, stock_lots_fixed (+48 more)

### Community 6 - "Community 6"
Cohesion: 0.06
Nodes (32): _allocate(), calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end() (+24 more)

### Community 7 - "Community 7"
Cohesion: 0.07
Nodes (24): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+16 more)

### Community 8 - "Community 8"
Cohesion: 0.07
Nodes (18): _clean(), create(), Customer, CustomerError, delete(), _duplicate(), _from_row(), get() (+10 more)

### Community 9 - "Community 9"
Cohesion: 0.06
Nodes (49): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+41 more)

### Community 10 - "Community 10"
Cohesion: 0.07
Nodes (5): opener_button(), open_documents(), open_ref(), ChartPoint, can_preview_statement()

### Community 12 - "Community 12"
Cohesion: 0.08
Nodes (30): account_statement(), balance_sheet(), bank_reconciliations(), build(), cash_flow(), credit_aging(), daily_sales(), deposit_balances() (+22 more)

### Community 13 - "Community 13"
Cohesion: 0.06
Nodes (6): _ElidedSummary, FoldableDetails, MultiPartySearch, PartyInfoStrip, PartyPopup, PartySearch

### Community 14 - "Community 14"
Cohesion: 0.07
Nodes (3): ListPage, deliver(), fetch_rows()

### Community 15 - "Community 15"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 16 - "Community 16"
Cohesion: 0.05
Nodes (10): DepositDialog, InterestRecognitionDialog, LotPriceDialog, Modal, ReverseOpeningDialog, ReceiptDialog, ReverseReceiptDialog, QuoteStateDialog (+2 more)

### Community 17 - "Community 17"
Cohesion: 0.08
Nodes (44): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+36 more)

### Community 18 - "Community 18"
Cohesion: 0.09
Nodes (25): hash_password(), new_recovery_key(), verify_password(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file() (+17 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 20 - "Community 20"
Cohesion: 0.11
Nodes (32): _active_managers(), audit(), audit_rows(), AuthError, change_own_password(), check_new_user(), _check_username(), configured_permission_limit() (+24 more)

### Community 21 - "Community 21"
Cohesion: 0.10
Nodes (24): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), opening_of() (+16 more)

### Community 22 - "Community 22"
Cohesion: 0.09
Nodes (5): _cell_text(), ReportsPage, publish(), done(), _Rows

### Community 23 - "Community 23"
Cohesion: 0.05
Nodes (9): DocumentEditor, NeedsEditor, PurchaseReturnEditor, QuantityEditor, DecisionEditor, MatchEditor, QuoteDraftEditor, ReceiveEditor (+1 more)

### Community 24 - "Community 24"
Cohesion: 0.09
Nodes (25): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units(), available_lots(), book_value(), check_picks() (+17 more)

### Community 25 - "Community 25"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 26 - "Community 26"
Cohesion: 0.10
Nodes (41): comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only, comparison_match_availability_snapshot, comparison_match_valid, comparison_matches (+33 more)

### Community 27 - "Community 27"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 28 - "Community 28"
Cohesion: 0.10
Nodes (18): cancel(), _digest(), drifted(), _existing(), gaps(), history(), _key(), latest() (+10 more)

### Community 29 - "Community 29"
Cohesion: 0.08
Nodes (40): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+32 more)

### Community 30 - "Community 30"
Cohesion: 0.09
Nodes (4): DashboardPage, on_done(), kpi_destination(), LineChart

### Community 31 - "Community 31"
Cohesion: 0.09
Nodes (22): _activation_prompt(), _cannot_open(), commercial_main(), _license_open_error(), main(), _mark(), _relaunch(), _restore_allowed() (+14 more)

### Community 33 - "Community 33"
Cohesion: 0.13
Nodes (32): backup_with_secret(), BackupInfo, BackupResult, change_backup_password(), _checked_device_dek(), copy_to_usb(), create_backup(), keys() (+24 more)

### Community 34 - "Community 34"
Cohesion: 0.08
Nodes (13): award_table(), _discount(), offer_table(), request_table(), _terms(), _count(), export_template(), ImportedQuote (+5 more)

### Community 37 - "Community 37"
Cohesion: 0.11
Nodes (34): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+26 more)

### Community 38 - "Community 38"
Cohesion: 0.08
Nodes (6): AdaptiveSplit, FormBody, HeaderPlacement, InvoiceWorkspace, PageFrame, scroll_content()

### Community 39 - "Community 39"
Cohesion: 0.10
Nodes (22): _age(), build_plan(), _candidate_quantities(), _check_capacities(), compare_offers(), dot_notes(), Issue, line_issues() (+14 more)

### Community 40 - "Community 40"
Cohesion: 0.09
Nodes (30): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+22 more)

### Community 41 - "Community 41"
Cohesion: 0.09
Nodes (34): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+26 more)

### Community 42 - "Community 42"
Cohesion: 0.14
Nodes (22): _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation (+14 more)

### Community 43 - "Community 43"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 45 - "Community 45"
Cohesion: 0.18
Nodes (29): allowed_states(), _calculation(), _customer(), _day(), _effective_state(), get_quote(), _has_activity(), history() (+21 more)

### Community 47 - "Community 47"
Cohesion: 0.09
Nodes (3): amount_or_percent_row(), AmountOrPercentRow, InvoiceLineTable

### Community 49 - "Community 49"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 50 - "Community 50"
Cohesion: 0.11
Nodes (15): _alive(), _command(), _damaged(), _Gone, _lower_priority(), main(), _open_writer(), _prepare() (+7 more)

### Community 51 - "Community 51"
Cohesion: 0.09
Nodes (13): run_scheduled_alone(), _allowed_kinds(), _condition(), Hit, _parameters(), _pattern(), _query(), resolve() (+5 more)

### Community 52 - "Community 52"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 53 - "Community 53"
Cohesion: 0.15
Nodes (13): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+5 more)

### Community 54 - "Community 54"
Cohesion: 0.07
Nodes (6): BackupStatus, snapshot(), choose_funding(), post_with_funding(), order_tier_rows(), read_terms()

### Community 56 - "Community 56"
Cohesion: 0.19
Nodes (26): RequestLine, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), _incoming_revision_requires_reason() (+18 more)

### Community 57 - "Community 57"
Cohesion: 0.14
Nodes (19): _document(), export_pdf(), export_xlsx(), band(), put(), text_height(), _footer_html(), _header_html() (+11 more)

### Community 58 - "Community 58"
Cohesion: 0.17
Nodes (18): add_custom_field(), all_fields(), by_barcode(), _clean(), create(), delete(), Field, fields() (+10 more)

### Community 59 - "Community 59"
Cohesion: 0.12
Nodes (3): price_basket(), CompareDialog, CompareModel

### Community 60 - "Community 60"
Cohesion: 0.14
Nodes (17): address(), EmailConfig, EmailError, host_name(), render_template(), _single_line(), validate_config(), account() (+9 more)

### Community 61 - "Community 61"
Cohesion: 0.12
Nodes (16): build_for(), cash_count_history(), _cell(), _cost_access(), _count_entry_matches(), _csv_head(), _csv_row(), journal() (+8 more)

### Community 62 - "Community 62"
Cohesion: 0.13
Nodes (25): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+17 more)

### Community 63 - "Community 63"
Cohesion: 0.14
Nodes (15): _apply_pragmas(), connection_gate(), db_path(), _is_empty(), _license_maintenance(), license_readonly(), NestedTransaction, open_db() (+7 more)

### Community 64 - "Community 64"
Cohesion: 0.17
Nodes (16): check(), clean(), _clean_identity(), _clean_print(), load(), put(), _put_fields(), save() (+8 more)

### Community 66 - "Community 66"
Cohesion: 0.13
Nodes (15): RfqError, balance(), confirm(), _confirm_in_transaction(), confirm_revision_quantities(), context(), enabled(), prepare() (+7 more)

### Community 67 - "Community 67"
Cohesion: 0.15
Nodes (15): size_search_key(), filename(), _additional_detail(), detail_text(), _email_detail(), entity_label(), _item_detail(), _item_tax() (+7 more)

### Community 68 - "Community 68"
Cohesion: 0.11
Nodes (5): NewUserDialog, RestoreConfirmDialog, TempPasswordDialog, UsersTab, PasswordEdit

### Community 69 - "Community 69"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 70 - "Community 70"
Cohesion: 0.09
Nodes (12): _balance_to(), collections(), count_variances(), installment_efficiency(), inventory_turnover(), _ledger_net(), purchase_returns(), returns() (+4 more)

### Community 71 - "Community 71"
Cohesion: 0.16
Nodes (14): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), _for_sale_line(), next_number_preview(), _payload_hash(), post_sale() (+6 more)

### Community 72 - "Community 72"
Cohesion: 0.14
Nodes (15): add_partner(), close_and_hand_over(), expense_accounts(), list_partners(), movement_info(), movement_vat_period(), Partner, partner_balance() (+7 more)

### Community 73 - "Community 73"
Cohesion: 0.14
Nodes (15): _funding_key(), _funding_parts(), _post_funding(), _post_locked(), post_movement(), post_movement_in_transaction(), post_supplier_payment_in_transaction(), post_vat_movement() (+7 more)

### Community 75 - "Community 75"
Cohesion: 0.14
Nodes (5): ClassifyDialog, _money(), _SegmentForm, SupplierReturnDialog, ValueDialog

### Community 77 - "Community 77"
Cohesion: 0.15
Nodes (12): _decode(), _hex(), LicenseError, _timestamp(), verify_token(), _read(), read_device(), read_license() (+4 more)

### Community 78 - "Community 78"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 79 - "Community 79"
Cohesion: 0.12
Nodes (9): parse_percent(), reserve_for(), ShareError, split(), _int(), purchase_line_split(), resolve_rate(), split_inclusive() (+1 more)

### Community 80 - "Community 80"
Cohesion: 0.13
Nodes (18): audit_log, audit_log_time, backup_runs_new, user_permissions, users, safe_counts, safe_counts_no_delete, safe_counts_no_update (+10 more)

### Community 81 - "Community 81"
Cohesion: 0.14
Nodes (13): collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract(), invoices_without_contract() (+5 more)

### Community 82 - "Community 82"
Cohesion: 0.14
Nodes (11): _balance(), _band(), dot_lots(), reorder_items(), reorder_rows(), turnover(), net_value(), Turnover (+3 more)

### Community 83 - "Community 83"
Cohesion: 0.12
Nodes (5): AdaptiveCards, AppearanceTab, ShortcutsTab, ShowKeyDialog, _table()

### Community 84 - "Community 84"
Cohesion: 0.16
Nodes (10): download(), identity(), open_print(), open_whatsapp(), _RecipientPicker, request_document(), request_table(), RequestPrintPreview (+2 more)

### Community 85 - "Community 85"
Cohesion: 0.15
Nodes (12): allocate(), fmt(), MoneyError, parse_money(), percent_of(), to_latin(), ltr(), norm_ar() (+4 more)

### Community 86 - "Community 86"
Cohesion: 0.12
Nodes (5): _LicensedConnection, LicenseGate, _maintenance_authorize(), owned_gate(), BackupRunner

### Community 87 - "Community 87"
Cohesion: 0.20
Nodes (13): cache_dir(), cache_path(), _delete(), open_writer(), over_caps(), quarantine(), _sidecars(), _stamp() (+5 more)

### Community 88 - "Community 88"
Cohesion: 0.12
Nodes (11): advisory_term_details(), edit_matches(), edit_need(), apply(), MatchModel, show_feedback(), show_offer_terms(), combo() (+3 more)

### Community 89 - "Community 89"
Cohesion: 0.14
Nodes (10): add_table(), details(), is_atomic_value(), metrics(), note(), read_only_table(), records(), section() (+2 more)

### Community 90 - "Community 90"
Cohesion: 0.13
Nodes (8): Fact, guidance(), Guidance, GuidedError, FundingRequired, NeedsConfirmation, _require_funded(), _short_cash()

### Community 92 - "Community 92"
Cohesion: 0.13
Nodes (4): InventoryPage, _cost_ok(), LotsPage, StockPage

### Community 95 - "Community 95"
Cohesion: 0.21
Nodes (8): License, device_code(), LicenseStatus, LicenseStore, _os_identity(), state_path(), trial_data_dir(), _valid_time()

### Community 96 - "Community 96"
Cohesion: 0.17
Nodes (10): chat_url(), normalize_phone(), render_message(), replace(), WhatsAppError, load(), reminder_context(), reminder_phone() (+2 more)

### Community 97 - "Community 97"
Cohesion: 0.19
Nodes (18): sale_quote_events, sale_quote_events_current, sale_quote_events_no_delete, sale_quote_events_no_update, sale_quote_revisions, sale_quote_revisions_no_delete, sale_quote_revisions_no_update, sale_quote_revisions_sequence (+10 more)

### Community 98 - "Community 98"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 99 - "Community 99"
Cohesion: 0.20
Nodes (11): blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period(), Locked, LockError, _require() (+3 more)

### Community 100 - "Community 100"
Cohesion: 0.14
Nodes (9): first_shortfall(), held_lots(), _held_lots(), live_oldest_dot(), lot_facts(), _negative_days(), negative_history(), _paths() (+1 more)

### Community 101 - "Community 101"
Cohesion: 0.13
Nodes (11): ask(), chip(), confirm_discard_invoice(), field_label(), form(), kbd(), kpi_tile(), kv_row() (+3 more)

### Community 105 - "Community 105"
Cohesion: 0.19
Nodes (18): purchase_request_line_insert, purchase_request_line_no_delete, purchase_request_line_no_update, purchase_request_lines, purchase_request_no_delete, purchase_request_no_update, purchase_request_revision_insert, purchase_request_revision_no_delete (+10 more)

### Community 106 - "Community 106"
Cohesion: 0.25
Nodes (15): _award(), choices(), _document(), _id(), _logo_digest(), _offer(), _one(), _payment() (+7 more)

### Community 107 - "Community 107"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 108 - "Community 108"
Cohesion: 0.19
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 110 - "Community 110"
Cohesion: 0.15
Nodes (4): _Receiver, run_async(), wait_all(), _Worker

### Community 111 - "Community 111"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 112 - "Community 112"
Cohesion: 0.22
Nodes (16): accounts, partners, partners_no_delete, treasury_movements, treasury_movements_no_delete, treasury_movements_no_update, opening_balance_lines_new, treasury_movements_no_delete (+8 more)

### Community 113 - "Community 113"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 114 - "Community 114"
Cohesion: 0.22
Nodes (13): _current(), _day(), get(), _get(), _id(), Line, needs(), recipient_name() (+5 more)

### Community 115 - "Community 115"
Cohesion: 0.17
Nodes (10): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+2 more)

### Community 116 - "Community 116"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 117 - "Community 117"
Cohesion: 0.18
Nodes (3): ItemFieldsTab, SalesOptionsTab, SettingsPage

### Community 118 - "Community 118"
Cohesion: 0.21
Nodes (3): alert_notice(), alert_text(), AlertCenter

### Community 120 - "Community 120"
Cohesion: 0.15
Nodes (4): PersonalClaimsDialog, PersonalCreditorDialog, PersonalRepaymentDialog, PersonalSupplierPaymentDialog

### Community 124 - "Community 124"
Cohesion: 0.25
Nodes (13): BackupError, _discard(), _has_users(), _keep_damaged(), _protect_restored_consents(), _protect_restored_email(), _require_restore_license(), restore_file() (+5 more)

### Community 125 - "Community 125"
Cohesion: 0.17
Nodes (7): Efficiency, efficiency(), expected(), interest_register(), InterestRegister, late_contracts(), unrecognised()

### Community 126 - "Community 126"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 127 - "Community 127"
Cohesion: 0.19
Nodes (10): account_balance(), available_for_debit(), _guard_operational_outflow(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry() (+2 more)

### Community 128 - "Community 128"
Cohesion: 0.22
Nodes (10): _basket(), _check_due_basis(), check_receipt_terms(), convert(), Converted, _pieces(), preview(), _receipt_pieces() (+2 more)

### Community 129 - "Community 129"
Cohesion: 0.23
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 130 - "Community 130"
Cohesion: 0.27
Nodes (14): _account_ok(), add_personal_creditor(), _digest(), _key(), pay_supplier_personal(), personal_history(), _personal_post_locked(), _personal_replay() (+6 more)

### Community 131 - "Community 131"
Cohesion: 0.18
Nodes (11): _attempt(), begin(), can_view(), confirm(), Contact, _contacts(), finish(), _fresh() (+3 more)

### Community 132 - "Community 132"
Cohesion: 0.12
Nodes (3): _HistoryModel, ReportModel, TupleModel

### Community 133 - "Community 133"
Cohesion: 0.17
Nodes (3): CancelPlanDialog, OfferAwardsDialog, SavedDocumentsDialog

### Community 134 - "Community 134"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 135 - "Community 135"
Cohesion: 0.22
Nodes (8): _check_rate(), CorruptSchedule, _day(), decode(), encode(), _int(), _month(), schedule_key()

### Community 136 - "Community 136"
Cohesion: 0.21
Nodes (11): configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled(), require_reminder_consent(), validate_config() (+3 more)

### Community 137 - "Community 137"
Cohesion: 0.22
Nodes (8): build(), _cash_balance(), _effective_kinds(), _entries(), Flow, source_name(), Statement, table_rows()

### Community 138 - "Community 138"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 139 - "Community 139"
Cohesion: 0.17
Nodes (6): _enabled(), historical_anomalies(), prepare(), seal(), icon(), svg_file()

### Community 140 - "Community 140"
Cohesion: 0.27
Nodes (13): attachment_filename(), attempt_status(), begin(), finish(), _key(), previous(), Previous, Result (+5 more)

### Community 141 - "Community 141"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 142 - "Community 142"
Cohesion: 0.15
Nodes (8): _aligned(), _bp_text(), _change(), income(), previous_range(), _purchases_grouped(), sales_profit(), _unit()

### Community 143 - "Community 143"
Cohesion: 0.17
Nodes (4): seed(), _qty(), RepairDialog, _today_edit()

### Community 144 - "Community 144"
Cohesion: 0.28
Nodes (14): _authorize(), _document(), _identity(), prepare_return_preview(), _purchase_document(), _recipient(), return_recipient(), ReturnDocument (+6 more)

### Community 152 - "Community 152"
Cohesion: 0.23
Nodes (7): can_view_history(), _document_label(), handoff(), last_reminder_text(), open_history(), _status_label(), WhatsAppHistoryDialog

### Community 153 - "Community 153"
Cohesion: 0.21
Nodes (8): _actual(), _bp(), build(), Doc, _expected(), Share, Statement, table_rows()

### Community 154 - "Community 154"
Cohesion: 0.26
Nodes (8): _clean(), create(), delete(), _duplicate(), get(), has_documents(), SupplierError, update()

### Community 155 - "Community 155"
Cohesion: 0.23
Nodes (6): _destination(), _export(), _filename(), _identity(), QuoteDocumentPreview, _write_image()

### Community 156 - "Community 156"
Cohesion: 0.17
Nodes (6): ask(), Confirm, _ContentFitFilter, info(), Message, SectionedFormModal

### Community 160 - "Community 160"
Cohesion: 0.24
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 161 - "Community 161"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 162 - "Community 162"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 163 - "Community 163"
Cohesion: 0.21
Nodes (5): _authenticated(), check_connection(), _connection_error(), deliver(), prepare_message()

### Community 164 - "Community 164"
Cohesion: 0.27
Nodes (13): personal_creditors, personal_creditors_no_delete, personal_creditors_no_update, personal_funding_creditor_date, personal_funding_documents, personal_funding_journal_guard, personal_funding_links, personal_funding_links_guard (+5 more)

### Community 165 - "Community 165"
Cohesion: 0.22
Nodes (5): collect(), slot(), display_labeler(), Figures, _labeler()

### Community 166 - "Community 166"
Cohesion: 0.22
Nodes (6): earlier_invoice_qty(), item_prices(), return_docs(), ReturnDoc, supplier_labels(), supplier_volumes()

### Community 167 - "Community 167"
Cohesion: 0.26
Nodes (3): Supplier, SupplierDialog, SuppliersPage

### Community 168 - "Community 168"
Cohesion: 0.27
Nodes (6): cleanup_abandoned_pdfs(), _preview_folder(), _private_directory(), _reparse(), _staging_root(), temporary_pdf()

### Community 175 - "Community 175"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 176 - "Community 176"
Cohesion: 0.18
Nodes (5): close_reads(), disable(), enable(), is_transient(), Store

### Community 177 - "Community 177"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 178 - "Community 178"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 179 - "Community 179"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 180 - "Community 180"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 181 - "Community 181"
Cohesion: 0.19
Nodes (5): BasketPrice, financial_segments(), FinancialSegment, quote_amounts(), QuoteAmounts

### Community 183 - "Community 183"
Cohesion: 0.15
Nodes (7): action_row(), activate_button(), danger_button(), deferred_button(), icon_button(), menu_button(), primary_button()

### Community 185 - "Community 185"
Cohesion: 0.19
Nodes (3): HistoryRecord, import_needs(), RequestNeedsDialog

### Community 187 - "Community 187"
Cohesion: 0.24
Nodes (3): EmailComposeDialog, _identity(), _make_pdf()

### Community 190 - "Community 190"
Cohesion: 0.24
Nodes (5): age_weeks(), DotError, mfg_key(), parse_dot(), _week_start()

### Community 191 - "Community 191"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 192 - "Community 192"
Cohesion: 0.29
Nodes (8): Pick, _best_complete(), cells_and_eligible(), decide(), _direct(), _distribution(), _manual(), _suggestion()

### Community 193 - "Community 193"
Cohesion: 0.42
Nodes (10): _copy_to_usb(), _forget_usb_stage(), _fsync(), _fsync_dir(), _remove_usb_stage(), _reserve_usb_stage(), _sha256(), _sweep_usb_stages() (+2 more)

### Community 194 - "Community 194"
Cohesion: 0.27
Nodes (7): build(), sections(), Line, _rows(), Section, Statement, table_rows()

### Community 195 - "Community 195"
Cohesion: 0.30
Nodes (7): _collections_in(), DashboardView, get(), period_range(), _period_start(), _sales_days(), visible_groups()

### Community 196 - "Community 196"
Cohesion: 0.32
Nodes (11): active_opening_lines, opening_balance_lines, opening_balance_lines_customer, opening_balance_lines_no_delete, opening_balance_lines_no_update, opening_balance_lines_supplier, opening_balances, opening_balances_no_delete (+3 more)

### Community 197 - "Community 197"
Cohesion: 0.27
Nodes (6): _choices(), load(), SalesOptions, SalesOptionsError, save(), _validated()

### Community 198 - "Community 198"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 203 - "Community 203"
Cohesion: 0.23
Nodes (5): create_party_from_search(), _NewSupplierDialog, phone_query(), QuickCustomerDialog, QuickPartyDialog

### Community 205 - "Community 205"
Cohesion: 0.20
Nodes (3): _combo(), PurchaseVatDialog, SupplierVatFields

### Community 208 - "Community 208"
Cohesion: 0.24
Nodes (5): mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 209 - "Community 209"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 210 - "Community 210"
Cohesion: 0.45
Nodes (9): _backend(), CredentialUnavailable, _current(), forget(), _password(), password_for_send(), _slot(), test_and_remember() (+1 more)

### Community 211 - "Community 211"
Cohesion: 0.24
Nodes (4): PostedReversal, ReversalError, reverse(), reversible()

### Community 212 - "Community 212"
Cohesion: 0.29
Nodes (6): can_see_purchases(), history(), ItemReference, _point(), PricePoint, references()

### Community 213 - "Community 213"
Cohesion: 0.24
Nodes (4): _context(), prepare(), QuotePreview, recipient()

### Community 214 - "Community 214"
Cohesion: 0.35
Nodes (8): _authorize(), _document(), installment_receipts(), prepare_receipt_preview(), receipt_recipient(), ReceiptDocument, ReceiptPreview, ReceiptRecipient

### Community 219 - "Community 219"
Cohesion: 0.29
Nodes (3): _PriceHistoryContent, PriceHistoryDialog, PriceHistoryPanel

### Community 222 - "Community 222"
Cohesion: 0.36
Nodes (7): can_view(), channels(), Contact, _email_contacts(), _email_kinds(), history(), _history()

### Community 223 - "Community 223"
Cohesion: 0.29
Nodes (5): Statement, statement(), StatementRow, summarize(), unassigned()

### Community 224 - "Community 224"
Cohesion: 0.29
Nodes (9): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_award_cancellations_not_received, rfq_awards_one_effective, rfq_revisions_blocked_by_award (+1 more)

### Community 225 - "Community 225"
Cohesion: 0.29
Nodes (4): build(), Row, Statement, table_rows()

### Community 234 - "Community 234"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 235 - "Community 235"
Cohesion: 0.44
Nodes (8): active_interest_recognitions, interest_recognition_reversals, interest_recognition_reversals_no_delete, interest_recognition_reversals_no_update, interest_recognitions, interest_recognitions_no_delete, interest_recognitions_no_update, interest_recognitions_period

### Community 246 - "Community 246"
Cohesion: 0.32
Nodes (5): health(), off_device_state(), _parse(), _recorded_copy_state(), same_drive_as_data()

### Community 247 - "Community 247"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 248 - "Community 248"
Cohesion: 0.50
Nodes (5): backups_dir(), data_dir(), db_path(), logs_dir(), looks_synced_or_network()

### Community 249 - "Community 249"
Cohesion: 0.32
Nodes (3): get_invoice(), InvoiceLine, InvoiceView

### Community 250 - "Community 250"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 251 - "Community 251"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 252 - "Community 252"
Cohesion: 0.36
Nodes (4): _render(), open_return_whatsapp(), return_table(), ReturnWhatsAppPreview

### Community 259 - "Community 259"
Cohesion: 0.32
Nodes (5): ltr_edit(), search_completer(), searchable_edit(), _SubmitLineEdit, trail_icon()

### Community 260 - "Community 260"
Cohesion: 0.38
Nodes (3): hidden_columns(), leaks(), requires_cost()

### Community 261 - "Community 261"
Cohesion: 0.48
Nodes (6): whatsapp_consents, whatsapp_customer_consent_active, whatsapp_customer_consent_history, whatsapp_supplier_consent_active, whatsapp_supplier_consent_history, whatsapp_supplier_consent_invalidate

### Community 262 - "Community 262"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 264 - "Community 264"
Cohesion: 0.48
Nodes (5): prepare(), Preview, Recipient, recipients(), _request()

### Community 265 - "Community 265"
Cohesion: 0.52
Nodes (5): approve(), _arguments(), Comparison, load(), _load()

### Community 266 - "Community 266"
Cohesion: 0.38
Nodes (3): _like(), lots(), summary()

### Community 273 - "Community 273"
Cohesion: 0.48
Nodes (3): field(), Field, ro_field()

### Community 275 - "Community 275"
Cohesion: 0.40
Nodes (5): app_meta, backup_runs, backup_runs_time, settings, backup_runs_time

### Community 276 - "Community 276"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 278 - "Community 278"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 279 - "Community 279"
Cohesion: 0.47
Nodes (3): get(), put(), put_preference()

### Community 282 - "Community 282"
Cohesion: 0.33
Nodes (3): confirm_warnings(), refuse(), show_guidance()

### Community 287 - "Community 287"
Cohesion: 0.60
Nodes (4): journal_entries_period_locked, period_locks, period_locks_no_delete, period_locks_no_update

### Community 288 - "Community 288"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

### Community 289 - "Community 289"
Cohesion: 0.40
Nodes (3): post_invoice_with_payment(), PostedPurchase, PurchaseFundingRequired

## Knowledge Gaps
- **151 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `PurchaseForm` connect `Community 48` to `Community 289`, `Community 38`, `Community 201`, `Community 42`, `Community 169`, `Community 233`, `Community 13`, `Community 205`, `Community 47`, `Community 202`, `Community 85`, `Community 122`, `Community 286`, `Community 255`?**
  _High betweenness centrality (0.040) - this node is a cross-community bridge._
- **Are the 100 inferred relationships involving `WhatsAppError` (e.g. with `_run()` and `configured_message()`) actually correct?**
  _`WhatsAppError` has 100 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.05800588078053996 - nodes in this community are weakly interconnected._
- **Why does `Modal` connect `Community 16` to `Community 0`, `Community 257`, `Community 2`, `Community 4`, `Community 133`, `Community 8`, `Community 11`, `Community 269`, `Community 270`, `Community 147`, `Community 148`, `Community 149`, `Community 156`, `Community 28`, `Community 159`, `Community 35`, `Community 292`, `Community 296`, `Community 297`, `Community 171`, `Community 300`, `Community 301`, `Community 302`, `Community 303`, `Community 304`, `Community 307`, `Community 187`, `Community 68`, `Community 202`, `Community 75`, `Community 203`, `Community 204`, `Community 205`, `Community 76`, `Community 83`, `Community 84`, `Community 88`, `Community 217`, `Community 218`, `Community 94`, `Community 228`, `Community 103`, `Community 236`, `Community 237`, `Community 240`, `Community 241`, `Community 245`, `Community 118`, `Community 120`, `Community 254`?**
  _High betweenness centrality (0.038) - this node is a cross-community bridge._
- **Are the 7 inferred relationships involving `Modal` (e.g. with `Notice` and `edit_need()`) actually correct?**
  _`Modal` has 7 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.0531883632089333 - nodes in this community are weakly interconnected._
- **Why does `WhatsAppError` connect `Community 96` to `Community 2`, `Community 131`, `Community 258`, `Community 136`, `Community 264`, `Community 8`, `Community 10`, `Community 271`, `Community 144`, `Community 272`, `Community 152`, `Community 155`, `Community 285`, `Community 158`, `Community 31`, `Community 159`, `Community 35`, `Community 167`, `Community 168`, `Community 296`, `Community 297`, `Community 52`, `Community 187`, `Community 203`, `Community 204`, `Community 207`, `Community 84`, `Community 213`, `Community 214`, `Community 220`, `Community 106`, `Community 107`, `Community 108`, `Community 109`, `Community 122`, `Community 252`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._