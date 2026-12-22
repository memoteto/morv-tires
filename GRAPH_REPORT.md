# Graph Report - morv  (2026-12-22)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 6596 nodes · 14911 edges · 346 communities (209 shown, 137 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 1112 edges (avg confidence: 0.92)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `2f690562`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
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
- Community 218
- Community 219
- Community 220
- Community 221
- Community 222
- Community 223
- Community 224
- Community 225
- Community 226
- Community 228
- Community 229
- Community 230
- Community 231
- Community 232
- Community 234
- Community 235
- Community 236
- Community 237
- Community 238
- Community 239
- Community 240
- Community 241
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
- Community 263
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
- Community 288
- Community 289
- Community 290
- Community 291
- Community 292
- Community 293
- Community 294
- Community 295
- Community 296
- Community 297
- Community 298
- Community 299
- Community 300
- Community 301
- Community 302
- Community 303
- Community 304
- Community 305
- Community 306
- Community 307
- Community 308
- Community 309

## God Nodes (most connected - your core abstractions)
1. `WhatsAppError` - 120 edges
2. `Modal` - 100 edges
3. `PosPage` - 86 edges
4. `RfqError` - 76 edges
5. `Table` - 70 edges
6. `ListPage` - 66 edges
7. `users` - 66 edges
8. `RfqPage` - 60 edges
9. `PurchaseForm` - 58 edges
10. `WorkspaceEditor` - 58 edges

## Surprising Connections (you probably didn't know these)
- `sample_installment_contract()` --uses--> `ContractView`  [INFERRED]
  ui/printing.py → infra/installment_view.py
- `apply()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `current_recipient()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `revoke_restored()` --uses--> `EmailError`  [INFERRED]
  infra/email_contacts.py → core/email_policy.py
- `handoff()` --uses--> `WhatsAppError`  [INFERRED]
  ui/whatsapp_history.py → core/whatsapp.py

## Import Cycles
- None detected.

## Communities (346 total, 137 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.05
Nodes (56): Fact, guidance(), Guidance, GuidedError, _account_ok(), add_partner(), add_personal_creditor(), close_and_hand_over() (+48 more)

### Community 1 - "Community 1"
Cohesion: 0.06
Nodes (51): account_statement(), balance_sheet(), _balance_to(), bank_reconciliations(), _bp_text(), build(), cash_count_history(), cash_flow() (+43 more)

### Community 2 - "Community 2"
Cohesion: 0.04
Nodes (75): customer_vehicles, customer_vehicles_customer, customer_vehicles_plate, customers, customers_name_norm, item_attrs, item_attrs_key_value, item_fields (+67 more)

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (68): cost_layers, cost_layers_fixed, cost_layers_no_delete, cost_layers_open, purchase_lines, purchase_lines_item, purchase_lines_no_delete, purchase_lines_no_update (+60 more)

### Community 5 - "Community 5"
Cohesion: 0.05
Nodes (7): _money_text(), SaleQuoteDialog, SaleQuotesPage, SalesPage, review(), SalesWorkspace, SaleReturnsWhatsAppDialog

### Community 7 - "Community 7"
Cohesion: 0.04
Nodes (18): FundingDialog, InterestRecognitionDialog, LotPriceDialog, ask(), Confirm, _ContentFitFilter, info(), Message (+10 more)

### Community 8 - "Community 8"
Cohesion: 0.06
Nodes (29): book_snapshot(), cancel_closing(), close_day(), close_in_tx(), Closed, ClosingError, coverage(), Coverage (+21 more)

### Community 9 - "Community 9"
Cohesion: 0.05
Nodes (22): _check_backing(), DepositError, _digest(), history(), _key(), _lines(), _post(), post_document() (+14 more)

### Community 10 - "Community 10"
Cohesion: 0.05
Nodes (41): buyer_national_id(), collection_view(), CollectionView, CollectRow, ContractView, count(), get_contract(), invoice_for_contract() (+33 more)

### Community 11 - "Community 11"
Cohesion: 0.05
Nodes (29): action_row(), activate_button(), ask(), chip(), confirm_discard_invoice(), _ContainsCompleter, danger_button(), deferred_button() (+21 more)

### Community 12 - "Community 12"
Cohesion: 0.06
Nodes (4): opener_button(), ChartPoint, read_terms(), placeholder()

### Community 14 - "Community 14"
Cohesion: 0.06
Nodes (28): _allocate(), calculate(), EirCashflow, EirError, EirMonth, EirSchedule, _iso(), _month_end() (+20 more)

### Community 15 - "Community 15"
Cohesion: 0.12
Nodes (40): backup_with_secret(), BackupError, BackupResult, copy_to_usb(), _copy_to_usb(), create_backup(), device_dek(), _discard() (+32 more)

### Community 16 - "Community 16"
Cohesion: 0.07
Nodes (7): _cell_text(), ReportsPage, use(), render(), publish(), done(), _Rows

### Community 18 - "Community 18"
Cohesion: 0.11
Nodes (35): _active_managers(), audit(), audit_rows(), AuthError, _burn_verify_time(), change_own_password(), check_new_user(), _check_username() (+27 more)

### Community 19 - "Community 19"
Cohesion: 0.09
Nodes (25): cancel(), difference_approved(), _digest(), drifted(), _existing(), gaps(), history(), _key() (+17 more)

### Community 20 - "Community 20"
Cohesion: 0.08
Nodes (19): _check_installment_vat(), _defective_sale_parts(), _installment_settlement(), InstallmentSettlement, _issue_parts(), _open_request(), _Part, _payload_hash() (+11 more)

### Community 21 - "Community 21"
Cohesion: 0.09
Nodes (33): _bounded_end(), _column_constraints(), _column_geometry(), _display_cell(), _document(), _draw_page(), export_pdf(), _footer_html() (+25 more)

### Community 23 - "Community 23"
Cohesion: 0.09
Nodes (26): AdjustLine, _digest(), _entry_lines(), _gain_cost(), _gain_writedown(), history(), link_gains(), _new_header() (+18 more)

### Community 24 - "Community 24"
Cohesion: 0.08
Nodes (3): ListPage, deliver(), fetch_rows()

### Community 25 - "Community 25"
Cohesion: 0.12
Nodes (34): Agreement, _agreement_body(), _agreement_card(), _agreement_section(), _band(), _compact_field_table(), _contact_bar(), content_px() (+26 more)

### Community 26 - "Community 26"
Cohesion: 0.09
Nodes (25): hash_password(), new_recovery_key(), verify_password(), _b64(), _check_ring(), _derive(), fingerprint(), _hash_file() (+17 more)

### Community 28 - "Community 28"
Cohesion: 0.06
Nodes (12): collect(), slot(), display_labeler(), Figures, _labeler(), earlier_invoice_qty(), item_prices(), return_docs() (+4 more)

### Community 29 - "Community 29"
Cohesion: 0.08
Nodes (41): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, journal_entries, journal_entries_no_delete, journal_entries_no_update (+33 more)

### Community 30 - "Community 30"
Cohesion: 0.05
Nodes (9): DocumentEditor, NeedsEditor, PurchaseReturnEditor, QuantityEditor, DecisionEditor, MatchEditor, QuoteDraftEditor, ReceiveEditor (+1 more)

### Community 31 - "Community 31"
Cohesion: 0.09
Nodes (25): InsufficientStock, plan_fifo(), plan_lots(), slice_cost(), take_units(), available_lots(), book_value(), check_picks() (+17 more)

### Community 32 - "Community 32"
Cohesion: 0.09
Nodes (24): applied_deposits(), cash_refunded(), collected_unrefunded(), credit_capacity(), credit_exposure(), customer_balance(), _daily_deposit_movements(), deposit_balance() (+16 more)

### Community 33 - "Community 33"
Cohesion: 0.12
Nodes (26): authorize(), classify(), _common(), DefectiveError, _digest(), Disposal, has_later(), impair() (+18 more)

### Community 34 - "Community 34"
Cohesion: 0.10
Nodes (23): _check_key(), choices(), _clearing_zero(), current(), _digest(), _entry(), _header(), OpeningError (+15 more)

### Community 35 - "Community 35"
Cohesion: 0.13
Nodes (31): _apply(), approve(), cancel(), _check_history(), _close(), _close_requests(), _commercial_gate(), _day() (+23 more)

### Community 36 - "Community 36"
Cohesion: 0.09
Nodes (4): DashboardPage, on_done(), kpi_destination(), LineChart

### Community 37 - "Community 37"
Cohesion: 0.11
Nodes (3): can_open(), RfqPage, save()

### Community 38 - "Community 38"
Cohesion: 0.10
Nodes (36): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_return, sale_return_lines, sale_return_lines_no_delete (+28 more)

### Community 39 - "Community 39"
Cohesion: 0.12
Nodes (22): _defective_value(), _digest(), history(), _key(), LineVat, post_return(), PostedReturn, preview_book_total() (+14 more)

### Community 40 - "Community 40"
Cohesion: 0.09
Nodes (19): _decode(), _hex(), _timestamp(), verify_token(), size_search_key(), clause_text(), _additional_detail(), detail_text() (+11 more)

### Community 41 - "Community 41"
Cohesion: 0.11
Nodes (22): chat_url(), normalize_phone(), configured_message(), confirmed_phone(), parse_reminder_offsets(), preview_fields(), preview_template(), require_enabled() (+14 more)

### Community 42 - "Community 42"
Cohesion: 0.11
Nodes (19): cache_dir(), cache_path(), close_reads(), _delete(), disable(), enable(), entry(), is_transient() (+11 more)

### Community 43 - "Community 43"
Cohesion: 0.08
Nodes (31): sale_lines, sale_lines_no_delete, sale_lines_no_update, sale_payments, sale_payments_no_delete, sale_payments_no_update, sales, sales_no_delete (+23 more)

### Community 44 - "Community 44"
Cohesion: 0.08
Nodes (10): load(), _AttachmentWhatsAppPreview, open_receipt_whatsapp(), open_return_whatsapp(), open_shared_whatsapp(), ReceiptWhatsAppPreview, return_table(), ReturnWhatsAppPreview (+2 more)

### Community 45 - "Community 45"
Cohesion: 0.08
Nodes (15): compact_document_image(), export_report_image(), printer_for(), PrintError, render_report(), authorize_commit(), report_spec(), render() (+7 more)

### Community 47 - "Community 47"
Cohesion: 0.10
Nodes (20): _activation_prompt(), _cannot_open(), commercial_main(), _license_open_error(), main(), _mark(), _relaunch(), _restore_allowed() (+12 more)

### Community 48 - "Community 48"
Cohesion: 0.10
Nodes (22): _age(), build_plan(), _candidate_quantities(), _check_capacities(), compare_offers(), dot_notes(), Issue, line_issues() (+14 more)

### Community 49 - "Community 49"
Cohesion: 0.09
Nodes (34): rfq_award_balances, rfq_award_cancellations, rfq_award_cancellations_line, rfq_award_cancellations_no_delete, rfq_award_cancellations_no_update, rfq_award_cancellations_valid, rfq_award_lines, rfq_award_lines_no_delete (+26 more)

### Community 50 - "Community 50"
Cohesion: 0.13
Nodes (15): day(), decode_line(), decode_terms(), Discount, encode(), integer(), OrderDiscount, period() (+7 more)

### Community 51 - "Community 51"
Cohesion: 0.14
Nodes (22): _allocate_freight(), _check_items(), _Checked, compute_allocations(), compute_line_taxes(), last_cost(), _legacy_payload_hash(), LineAllocation (+14 more)

### Community 52 - "Community 52"
Cohesion: 0.18
Nodes (29): allowed_states(), _calculation(), _customer(), _day(), _effective_state(), get_quote(), _has_activity(), history() (+21 more)

### Community 53 - "Community 53"
Cohesion: 0.11
Nodes (26): installment_contracts, installment_contracts_customer, installment_contracts_no_delete, installment_contracts_no_update, installment_rows, installment_rows_due, installment_rows_no_delete, installment_rows_no_update (+18 more)

### Community 54 - "Community 54"
Cohesion: 0.11
Nodes (30): rfq_invites, rfq_invites_append_open, rfq_invites_no_delete, rfq_invites_no_update, rfq_invites_supplier, rfq_lines, rfq_lines_append_open, rfq_lines_item (+22 more)

### Community 55 - "Community 55"
Cohesion: 0.11
Nodes (15): _alive(), _command(), _damaged(), _Gone, _lower_priority(), main(), _open_writer(), _prepare() (+7 more)

### Community 56 - "Community 56"
Cohesion: 0.13
Nodes (14): copy_plain(), directory(), open_output(), _output_opener(), prepare_database(), _restrict(), restrict_existing(), cleanup_abandoned_pdfs() (+6 more)

### Community 57 - "Community 57"
Cohesion: 0.14
Nodes (19): check(), clean(), _clean_identity(), _clean_legal(), _clean_print(), identity_snapshot(), load(), put() (+11 more)

### Community 58 - "Community 58"
Cohesion: 0.09
Nodes (10): ButtonHighlight, ControlFeedback, install(), apply(), available_fonts(), colors(), load_bundled_fonts(), palette() (+2 more)

### Community 59 - "Community 59"
Cohesion: 0.10
Nodes (3): amount_or_percent_row(), AmountOrPercentRow, InvoiceLineTable

### Community 60 - "Community 60"
Cohesion: 0.11
Nodes (24): audit_log, audit_log_time, backup_runs_new, user_permissions, users, safe_counts, safe_counts_no_delete, safe_counts_no_update (+16 more)

### Community 61 - "Community 61"
Cohesion: 0.17
Nodes (21): apply_card(), card_state(), _card_state(), CardConsent, check_card(), _check_recipient(), Consent, consented_phones() (+13 more)

### Community 62 - "Community 62"
Cohesion: 0.09
Nodes (3): DocumentDraftDialog, DocumentTableDialog, _DraftFormScroll

### Community 63 - "Community 63"
Cohesion: 0.11
Nodes (5): ContractsPage, choose(), deliver(), fetch(), _RowsWithKpis

### Community 64 - "Community 64"
Cohesion: 0.12
Nodes (3): PartyInfoStrip, PartyPopup, PartySearch

### Community 65 - "Community 65"
Cohesion: 0.21
Nodes (26): RfqError, _append_request(), cancel_request(), _current(), get_quote(), get_request(), _hash(), _incoming_revision_requires_reason() (+18 more)

### Community 66 - "Community 66"
Cohesion: 0.12
Nodes (25): accounts, app_meta, backup_runs, backup_runs_time, settings, backup_runs_time, partners, partners_no_delete (+17 more)

### Community 67 - "Community 67"
Cohesion: 0.14
Nodes (28): comparison_cycles, comparison_cycles_has_inputs, comparison_cycles_new_open, comparison_cycles_no_delete, comparison_cycles_seal_only, comparison_match_availability_snapshot, comparison_match_valid, comparison_matches (+20 more)

### Community 68 - "Community 68"
Cohesion: 0.11
Nodes (16): add_reviewed_sharing(), _document_menu_actions(), installment_contract_document(), installment_schedule_document(), installment_statement_document(), open_installment_documents(), load(), open_installment_statement() (+8 more)

### Community 70 - "Community 70"
Cohesion: 0.15
Nodes (16): ClauseError, ClauseSet, decode(), decode_seller(), encode(), encode_contract(), load(), save() (+8 more)

### Community 71 - "Community 71"
Cohesion: 0.09
Nodes (8): Kind, BackupStatus, snapshot(), post_invoice_with_payment(), PostedPurchase, PurchaseFundingRequired, choose_funding(), post_with_funding()

### Community 72 - "Community 72"
Cohesion: 0.13
Nodes (16): _apply_pragmas(), connection_gate(), db_path(), _is_empty(), _license_maintenance(), license_readonly(), NestedTransaction, open_db() (+8 more)

### Community 73 - "Community 73"
Cohesion: 0.13
Nodes (25): cost_allocations, cost_allocations_issue, cost_allocations_layer, cost_allocations_no_delete, cost_allocations_no_update, cost_allocations_purchase_return, cost_allocations_return, purchase_return_lines (+17 more)

### Community 74 - "Community 74"
Cohesion: 0.17
Nodes (17): add_custom_field(), by_barcode(), _clean(), create(), delete(), Field, fields(), get() (+9 more)

### Community 75 - "Community 75"
Cohesion: 0.13
Nodes (11): add_table(), details(), fit_table_rows(), is_atomic_value(), metrics(), note(), records(), section() (+3 more)

### Community 76 - "Community 76"
Cohesion: 0.10
Nodes (6): _LicensedConnection, LicenseGate, _maintenance_authorize(), owned_gate(), BackupRunner, Session

### Community 77 - "Community 77"
Cohesion: 0.14
Nodes (5): _PagedPreview, PrintPreview, ReportPreview, send(), shape_for()

### Community 79 - "Community 79"
Cohesion: 0.13
Nodes (4): QuoteOptionsDialog, QuoteRevisionReasonDialog, SupplierQuoteDialog, _value()

### Community 81 - "Community 81"
Cohesion: 0.26
Nodes (19): _aces(), _api(), _check(), _dacl(), _descriptor(), directory(), _ensure(), _FileInformation (+11 more)

### Community 82 - "Community 82"
Cohesion: 0.13
Nodes (6): ClassifyDialog, _money(), _SegmentForm, SupplierReturnDialog, _today_edit(), ValueDialog

### Community 83 - "Community 83"
Cohesion: 0.08
Nodes (5): _HistoryModel, ReportModel, QuoteDraftModel, TupleModel, _StatementModel

### Community 84 - "Community 84"
Cohesion: 0.15
Nodes (3): BackupTab, SecretDialog, ShowKeyDialog

### Community 85 - "Community 85"
Cohesion: 0.18
Nodes (16): additional_blockers(), _bank_blockers(), BankApproval, blockers(), _digest(), _interest_blockers(), latest_lock(), lock_period() (+8 more)

### Community 86 - "Community 86"
Cohesion: 0.21
Nodes (14): _digest(), distribute(), _key(), latest_distribution(), Posted, preview(), Preview, ProfitError (+6 more)

### Community 87 - "Community 87"
Cohesion: 0.16
Nodes (14): _check_customer(), _check_items(), _check_pricing(), compute_sale_totals(), _for_sale_line(), next_number_preview(), _payload_hash(), post_sale() (+6 more)

### Community 88 - "Community 88"
Cohesion: 0.11
Nodes (12): load(), review(), reviewed_sharing_entries(), checked(), email(), whatsapp(), whatsapp_action(), can_preview_statement() (+4 more)

### Community 89 - "Community 89"
Cohesion: 0.14
Nodes (10): download(), identity(), open_print(), open_whatsapp(), _RecipientPicker, request_document(), request_table(), RequestPrintPreview (+2 more)

### Community 90 - "Community 90"
Cohesion: 0.16
Nodes (12): is_current(), _layer(), _nonneg(), nrv_unit(), NrvError, Restore, restore_on_return(), return_parts() (+4 more)

### Community 91 - "Community 91"
Cohesion: 0.12
Nodes (9): parse_percent(), reserve_for(), ShareError, split(), _int(), purchase_line_split(), resolve_rate(), split_inclusive() (+1 more)

### Community 92 - "Community 92"
Cohesion: 0.14
Nodes (11): _balance(), _band(), dot_lots(), reorder_items(), reorder_rows(), turnover(), net_value(), Turnover (+3 more)

### Community 93 - "Community 93"
Cohesion: 0.13
Nodes (8): _destination(), _export(), _filename(), _identity(), open_document(), quote_document(), QuoteDocumentPreview, QuoteShareDialog

### Community 94 - "Community 94"
Cohesion: 0.17
Nodes (13): _clean(), create(), CustomerError, delete(), _duplicate(), _from_row(), get(), get_search_row() (+5 more)

### Community 95 - "Community 95"
Cohesion: 0.10
Nodes (14): build_for(), _cell(), _cost_access(), _csv_head(), _csv_row(), journal(), _journal_count(), journal_csv() (+6 more)

### Community 96 - "Community 96"
Cohesion: 0.16
Nodes (6): AccountFiltersMixin, InstallmentReceiptsDialog, load(), fetch(), loaded(), load()

### Community 98 - "Community 98"
Cohesion: 0.14
Nodes (6): _launch(), _Receiver, run_async(), run_task(), wait_all(), _Worker

### Community 99 - "Community 99"
Cohesion: 0.22
Nodes (6): License, LicenseStatus, LicenseStore, state_path(), trial_data_dir(), _valid_time()

### Community 100 - "Community 100"
Cohesion: 0.13
Nodes (4): InventoryPage, _cost_ok(), LotsPage, StockPage

### Community 101 - "Community 101"
Cohesion: 0.16
Nodes (15): _agreement_identity(), body_html(), document_html(), _fit_clause_size(), _hold_order(), _keep_spaces(), _layout(), _load_images() (+7 more)

### Community 103 - "Community 103"
Cohesion: 0.20
Nodes (12): active(), Alert, allowed(), _cached(), can_open(), _debt_alert(), _due_alerts(), get() (+4 more)

### Community 104 - "Community 104"
Cohesion: 0.19
Nodes (18): sale_quote_events, sale_quote_events_current, sale_quote_events_no_delete, sale_quote_events_no_update, sale_quote_revisions, sale_quote_revisions_no_delete, sale_quote_revisions_no_update, sale_quote_revisions_sequence (+10 more)

### Community 105 - "Community 105"
Cohesion: 0.18
Nodes (19): purchase_request_line_insert, purchase_request_line_no_delete, purchase_request_line_no_update, purchase_request_lines, purchase_request_no_delete, purchase_request_no_update, purchase_request_revision_insert, purchase_request_revision_no_delete (+11 more)

### Community 106 - "Community 106"
Cohesion: 0.18
Nodes (11): collect_payment(), ContractError, Guarantor, _hash(), _payment_hash(), post_contract(), PostedContract, PostedPayment (+3 more)

### Community 107 - "Community 107"
Cohesion: 0.14
Nodes (9): first_shortfall(), held_lots(), _held_lots(), live_oldest_dot(), lot_facts(), _negative_days(), negative_history(), _paths() (+1 more)

### Community 108 - "Community 108"
Cohesion: 0.21
Nodes (17): _authorize(), _document(), _identity(), local_document(), local_sale_returns(), prepare_return_preview(), _purchase_document(), _recipient() (+9 more)

### Community 109 - "Community 109"
Cohesion: 0.18
Nodes (3): alert_parts(), alert_text(), AlertCenter

### Community 112 - "Community 112"
Cohesion: 0.23
Nodes (13): address(), EmailConfig, EmailError, host_name(), render_template(), _single_line(), validate_config(), account() (+5 more)

### Community 113 - "Community 113"
Cohesion: 0.19
Nodes (14): _award(), choices(), _document(), _id(), _logo_digest(), _offer(), _one(), prepare() (+6 more)

### Community 114 - "Community 114"
Cohesion: 0.16
Nodes (14): _open_request(), prepare_rfq_preview(), prepare_sale_preview(), prepare_statement_preview(), rfq_recipients(), RfqPreview, RfqRecipients, sale_recipient() (+6 more)

### Community 116 - "Community 116"
Cohesion: 0.13
Nodes (6): create_party_from_search(), _NewSupplierDialog, phone_query(), QuickCustomerDialog, QuickPartyDialog, ConsentCheckBox

### Community 117 - "Community 117"
Cohesion: 0.22
Nodes (3): InternalRecipientSettings, SalesOptionsTab, SettingsPage

### Community 118 - "Community 118"
Cohesion: 0.20
Nodes (4): _amount(), _operation(), PartyAccountDialog, loaded()

### Community 119 - "Community 119"
Cohesion: 0.16
Nodes (8): compute(), customer_figures(), financing_base(), _half_up(), InterestTax, InterestTaxError, split_monthly(), quote()

### Community 120 - "Community 120"
Cohesion: 0.20
Nodes (16): inventory_writedown_lines, inventory_writedown_lines_layer, inventory_writedown_lines_no_delete, inventory_writedown_lines_no_update, inventory_writedowns, inventory_writedowns_final, inventory_writedowns_identity, inventory_writedowns_new_valuation (+8 more)

### Community 121 - "Community 121"
Cohesion: 0.15
Nodes (9): apply(), current_recipient(), revoke_restored(), can_see_purchases(), history(), ItemReference, _point(), PricePoint (+1 more)

### Community 122 - "Community 122"
Cohesion: 0.22
Nodes (13): _current(), _day(), get(), _get(), _id(), Line, needs(), recipient_name() (+5 more)

### Community 123 - "Community 123"
Cohesion: 0.21
Nodes (11): _allows_dot(), _basket(), _check_due_basis(), check_receipt_terms(), convert(), Converted, _pieces(), preview() (+3 more)

### Community 124 - "Community 124"
Cohesion: 0.17
Nodes (10): count(), customer_stats(), get_sale(), _like(), list_sales(), refund_methods(), returnable_lines(), ReturnableLine (+2 more)

### Community 125 - "Community 125"
Cohesion: 0.21
Nodes (9): _check(), installment_tax_active(), last_change(), load(), needs_confirmation(), save(), _stored(), TaxSettings (+1 more)

### Community 126 - "Community 126"
Cohesion: 0.21
Nodes (13): _authorized_ids(), _day(), _eligible_ids(), _enabled_config(), prepare_reminder_preview(), _recipient(), reminder_count(), reminder_list_view() (+5 more)

### Community 128 - "Community 128"
Cohesion: 0.14
Nodes (5): PagedDocumentTableDialog, edit_need(), show_feedback(), document_detail(), rtl_message_edit()

### Community 130 - "Community 130"
Cohesion: 0.15
Nodes (4): PersonalClaimsDialog, PersonalCreditorDialog, PersonalRepaymentDialog, PersonalSupplierPaymentDialog

### Community 134 - "Community 134"
Cohesion: 0.22
Nodes (8): _check_rate(), CorruptSchedule, _day(), decode(), encode(), _int(), _month(), schedule_key()

### Community 135 - "Community 135"
Cohesion: 0.18
Nodes (8): allocate(), MoneyError, parse_money(), percent_of(), to_latin(), account_display_name(), norm_ar(), scanner_fix()

### Community 136 - "Community 136"
Cohesion: 0.21
Nodes (15): credential_token(), attachment_filename(), attempt_status(), begin(), filename(), finish(), _key(), previous() (+7 more)

### Community 137 - "Community 137"
Cohesion: 0.17
Nodes (7): Efficiency, efficiency(), expected(), interest_register(), InterestRegister, late_contracts(), unrecognised()

### Community 138 - "Community 138"
Cohesion: 0.24
Nodes (8): _closed_month_end(), evaluate(), _has_generation(), PostedRecognition, recognise_in_tx(), recognise_month(), RecognitionError, _schedule_hash()

### Community 139 - "Community 139"
Cohesion: 0.19
Nodes (10): account_balance(), available_for_debit(), _guard_operational_outflow(), incomplete_entries(), LedgerError, locked_through(), open_entries(), post_entry() (+2 more)

### Community 140 - "Community 140"
Cohesion: 0.22
Nodes (13): award_table(), _discount(), external_award(), _external_award(), external_offer(), _external_offer(), _money_totals(), offer_table() (+5 more)

### Community 141 - "Community 141"
Cohesion: 0.25
Nodes (3): Supplier, SupplierDialog, SuppliersPage

### Community 142 - "Community 142"
Cohesion: 0.18
Nodes (11): _attempt(), begin(), can_view(), confirm(), Contact, _contacts(), finish(), _fresh() (+3 more)

### Community 143 - "Community 143"
Cohesion: 0.17
Nodes (7): can_view_history(), _document_label(), handoff(), last_reminder_text(), open_history(), _status_label(), WhatsAppHistoryDialog

### Community 144 - "Community 144"
Cohesion: 0.15
Nodes (5): open_record(), open_supplier_payment_document(), load_payment(), ReversePurchaseReturnDialog, SupplierReturnsDialog

### Community 147 - "Community 147"
Cohesion: 0.13
Nodes (3): _button(), SessionPanel, StatusLed

### Community 148 - "Community 148"
Cohesion: 0.15
Nodes (12): BackupInfo, device_key_state(), health(), list_backups(), off_device_state(), _parse(), _prove_legacy_key(), prune() (+4 more)

### Community 149 - "Community 149"
Cohesion: 0.22
Nodes (8): build(), _cash_balance(), _effective_kinds(), _entries(), Flow, source_name(), Statement, table_rows()

### Community 150 - "Community 150"
Cohesion: 0.21
Nodes (13): defective_stock, defective_stock_frozen_columns, defective_stock_item, defective_stock_no_delete, defective_disposal_lines, defective_disposal_lines_immutable, defective_disposal_lines_no_delete, defective_disposal_lines_range (+5 more)

### Community 151 - "Community 151"
Cohesion: 0.19
Nodes (8): _actual(), _bp(), build(), Doc, _expected(), Share, Statement, table_rows()

### Community 152 - "Community 152"
Cohesion: 0.20
Nodes (7): allowed_prices(), base_prices(), effective(), get(), LotPriceError, set_prices(), tier_price()

### Community 153 - "Community 153"
Cohesion: 0.20
Nodes (10): approve(), AwardSaved, _basket_snapshot(), cancel_award(), _effective(), get_awards(), _last_award(), load_inputs() (+2 more)

### Community 155 - "Community 155"
Cohesion: 0.25
Nodes (3): HistoryDialog, changed(), loaded()

### Community 156 - "Community 156"
Cohesion: 0.22
Nodes (3): ClauseControl, ClauseDialog, ClauseTextDialog

### Community 159 - "Community 159"
Cohesion: 0.20
Nodes (3): PurchasesListPage, load(), review()

### Community 163 - "Community 163"
Cohesion: 0.13
Nodes (15): supplier_quote_chain, supplier_quote_revisions, supplier_quote_revisions_no_delete, supplier_quote_revisions_seal_only, supplier_quote_seal_has_lines, supplier_quotes_history, supplier_quote_chain, supplier_quote_identity_valid (+7 more)

### Community 164 - "Community 164"
Cohesion: 0.22
Nodes (9): _access(), AccountPage, can_preview(), document_sources(), _metrics(), page(), Record, record() (+1 more)

### Community 165 - "Community 165"
Cohesion: 0.26
Nodes (8): _clean(), create(), delete(), _duplicate(), get(), has_documents(), SupplierError, update()

### Community 166 - "Community 166"
Cohesion: 0.16
Nodes (3): CustomerDialog, VehicleDialog, EmailContactField

### Community 167 - "Community 167"
Cohesion: 0.20
Nodes (5): EmailComposeDialog, _identity(), _make_pdf(), _render(), document()

### Community 168 - "Community 168"
Cohesion: 0.16
Nodes (3): FoldableDetails, MultiPartySearch, icon_button()

### Community 170 - "Community 170"
Cohesion: 0.16
Nodes (9): Document, Line, paint(), preview_image(), sample_document(), to_printer(), write_pdf(), receipt_document() (+1 more)

### Community 171 - "Community 171"
Cohesion: 0.23
Nodes (8): add_months(), _check_date(), _days_in_month(), Instalment, InstalmentError, markup_of(), Plan, plan()

### Community 172 - "Community 172"
Cohesion: 0.26
Nodes (10): LicenseError, device_code(), _os_identity(), _read(), read_device(), read_license(), _validate(), _write() (+2 more)

### Community 173 - "Community 173"
Cohesion: 0.32
Nodes (7): _cashflows(), _day(), ModificationError, ModificationValuation, _money(), _present_value(), remeasure()

### Community 174 - "Community 174"
Cohesion: 0.21
Nodes (5): _authenticated(), check_connection(), _connection_error(), deliver(), prepare_message()

### Community 175 - "Community 175"
Cohesion: 0.25
Nodes (8): build(), _build(), sections(), Line, _rows(), Section, Statement, table_rows()

### Community 176 - "Community 176"
Cohesion: 0.18
Nodes (13): items, supplier_availability_groups, supplier_availability_groups_no_delete, supplier_availability_groups_no_update, supplier_quote_lines_r1, supplier_quote_lot_group_valid, supplier_quote_lots, supplier_quote_lots_no_delete (+5 more)

### Community 177 - "Community 177"
Cohesion: 0.27
Nodes (13): personal_creditors, personal_creditors_no_delete, personal_creditors_no_update, personal_funding_creditor_date, personal_funding_documents, personal_funding_journal_guard, personal_funding_links, personal_funding_links_guard (+5 more)

### Community 178 - "Community 178"
Cohesion: 0.29
Nodes (9): backups_dir(), data_dir(), db_path(), _drive_is_remote(), logs_dir(), looks_synced_or_network(), _mount_table(), _remote_mount() (+1 more)

### Community 179 - "Community 179"
Cohesion: 0.22
Nodes (9): prepare(), Preview, Recipient, recipient(), _resolve(), _context(), prepare(), QuotePreview (+1 more)

### Community 180 - "Community 180"
Cohesion: 0.22
Nodes (8): _count(), export_template(), ImportedQuote, _money(), _put(), read_quote(), _require(), _text()

### Community 181 - "Community 181"
Cohesion: 0.20
Nodes (6): BasketPrice, financial_segments(), FinancialSegment, price_basket(), quote_amounts(), QuoteAmounts

### Community 183 - "Community 183"
Cohesion: 0.23
Nodes (3): _combo(), invoice_vat_control(), PurchaseVatDetails

### Community 184 - "Community 184"
Cohesion: 0.20
Nodes (3): PlanMixin, _amount(), FinancialDetailsDialog

### Community 187 - "Community 187"
Cohesion: 0.16
Nodes (3): NewUserDialog, TempPasswordDialog, PasswordEdit

### Community 188 - "Community 188"
Cohesion: 0.26
Nodes (6): _dpapi(), forget_dek(), key_path(), KeystoreError, load_dek(), save_dek()

### Community 189 - "Community 189"
Cohesion: 0.23
Nodes (7): cumulative(), limits(), replay(), Segment, segments(), unit_values(), ex_vat()

### Community 190 - "Community 190"
Cohesion: 0.29
Nodes (12): profit_distribution_lines, profit_distribution_lines_no_delete, profit_distribution_lines_no_update, profit_distributions, profit_distributions_no_delete, profit_distributions_no_update, profit_share_lines, profit_share_lines_no_delete (+4 more)

### Community 191 - "Community 191"
Cohesion: 0.32
Nodes (8): applied(), _checksum(), current_version(), load_migrations(), migrate(), Migration, MigrationError, pending()

### Community 192 - "Community 192"
Cohesion: 0.17
Nodes (6): disposal_lines(), history(), _like(), origin(), rows(), totals()

### Community 193 - "Community 193"
Cohesion: 0.27
Nodes (9): _allowed_kinds(), _condition(), Hit, _parameters(), _pattern(), _query(), resolve(), search() (+1 more)

### Community 194 - "Community 194"
Cohesion: 0.22
Nodes (6): build(), Line, period_range(), Statement, _sums(), table_rows()

### Community 195 - "Community 195"
Cohesion: 0.21
Nodes (5): has_reversible(), PostedReversal, ReversalError, reverse(), reversible()

### Community 196 - "Community 196"
Cohesion: 0.22
Nodes (5): approve(), _arguments(), Comparison, load(), _load()

### Community 197 - "Community 197"
Cohesion: 0.23
Nodes (3): AdaptiveCards, AppearanceTab, ShortcutsTab

### Community 202 - "Community 202"
Cohesion: 0.21
Nodes (3): AccountReportActionsMixin, document_menu(), report_download_entries()

### Community 205 - "Community 205"
Cohesion: 0.24
Nodes (5): age_weeks(), DotError, mfg_key(), parse_dot(), _week_start()

### Community 206 - "Community 206"
Cohesion: 0.21
Nodes (5): check_condition(), check_reason(), returnable(), ReturnRuleError, tax_portion()

### Community 207 - "Community 207"
Cohesion: 0.29
Nodes (8): Pick, _best_complete(), cells_and_eligible(), decide(), _direct(), _distribution(), _manual(), _suggestion()

### Community 210 - "Community 210"
Cohesion: 0.30
Nodes (7): _collections_in(), DashboardView, get(), period_range(), _period_start(), _sales_days(), visible_groups()

### Community 211 - "Community 211"
Cohesion: 0.23
Nodes (7): balance(), confirm(), _confirm_in_transaction(), confirm_revision_quantities(), context(), enabled(), prepare()

### Community 212 - "Community 212"
Cohesion: 0.18
Nodes (7): current_revisions(), get_offer(), history(), identity_for_revision(), list_offers(), offer_total(), reuse_items()

### Community 213 - "Community 213"
Cohesion: 0.26
Nodes (7): account_names(), balances(), count(), EntryView, get_entry(), movements(), _where()

### Community 215 - "Community 215"
Cohesion: 0.21
Nodes (3): HistoryRecord, import_needs(), RequestNeedsDialog

### Community 220 - "Community 220"
Cohesion: 0.29
Nodes (10): fmt(), ltr(), advisory_term_details(), commercial_term_details(), amount(), discount(), show_offer_terms(), combo() (+2 more)

### Community 221 - "Community 221"
Cohesion: 0.24
Nodes (5): mobile(), national_id(), suggest_item_code(), tire_size(), ValidationError

### Community 222 - "Community 222"
Cohesion: 0.31
Nodes (11): change_backup_password(), _checked_device_dek(), keys(), _keyring(), prepare_keyring(), regenerate_recovery_key(), relink_device(), _require_key_change() (+3 more)

### Community 223 - "Community 223"
Cohesion: 0.27
Nodes (6): daily_debt_movements(), Statement, statement(), StatementRow, summarize(), unassigned()

### Community 224 - "Community 224"
Cohesion: 0.25
Nodes (4): apply(), BackfillError, Plan, plan()

### Community 225 - "Community 225"
Cohesion: 0.45
Nodes (9): _backend(), CredentialUnavailable, _current(), forget(), _password(), password_for_send(), _slot(), test_and_remember() (+1 more)

### Community 226 - "Community 226"
Cohesion: 0.31
Nodes (7): _authorize(), _document(), installment_receipts(), prepare_receipt_preview(), receipt_recipient(), ReceiptPreview, ReceiptRecipient

### Community 236 - "Community 236"
Cohesion: 0.29
Nodes (3): _PriceHistoryContent, PriceHistoryDialog, PriceHistoryPanel

### Community 237 - "Community 237"
Cohesion: 0.29
Nodes (9): purchase_rfq_links, purchase_rfq_links_award, purchase_rfq_links_no_delete, purchase_rfq_links_no_update, purchase_rfq_links_valid, rfq_award_cancellations_not_received, rfq_awards_one_effective, rfq_revisions_blocked_by_award (+1 more)

### Community 238 - "Community 238"
Cohesion: 0.29
Nodes (4): build(), Row, Statement, table_rows()

### Community 239 - "Community 239"
Cohesion: 0.31
Nodes (6): opening_voucher(), report_table(), ReportScope, resolve(), _table(), treasury_voucher()

### Community 251 - "Community 251"
Cohesion: 0.28
Nodes (4): allocate(), check_payments(), Payment, SaleRuleError

### Community 252 - "Community 252"
Cohesion: 0.42
Nodes (7): can_view(), channels(), Contact, _email_contacts(), _email_kinds(), history(), _history()

### Community 253 - "Community 253"
Cohesion: 0.47
Nodes (6): current(), load(), Recipient, require_manager(), save(), _validated()

### Community 254 - "Community 254"
Cohesion: 0.31
Nodes (4): get_invoice(), invoice_document(), InvoiceLine, InvoiceView

### Community 255 - "Community 255"
Cohesion: 0.39
Nodes (6): _authorized(), _internal(), prepare(), Preview, Recipient, recipient()

### Community 263 - "Community 263"
Cohesion: 0.39
Nodes (3): _discard_plain_copies(), open_main_db(), _pre_migration_backup()

### Community 264 - "Community 264"
Cohesion: 0.46
Nodes (7): installment_modifications, installment_modifications_contract, installment_modifications_no_delete, installment_modifications_no_update, installment_modified_cashflows, installment_modified_cashflows_no_delete, installment_modified_cashflows_no_update

### Community 265 - "Community 265"
Cohesion: 0.39
Nodes (7): whatsapp_consents, whatsapp_customer_consent_active, whatsapp_customer_consent_history, whatsapp_customer_consent_invalidate, whatsapp_supplier_consent_active, whatsapp_supplier_consent_history, whatsapp_supplier_consent_invalidate

### Community 266 - "Community 266"
Cohesion: 0.43
Nodes (4): _enabled(), historical_anomalies(), prepare(), seal()

### Community 267 - "Community 267"
Cohesion: 0.43
Nodes (3): SaleLineIn, SellDialog, post()

### Community 268 - "Community 268"
Cohesion: 0.43
Nodes (5): build(), Difference, _live_differences(), PartnerDebt, Report

### Community 277 - "Community 277"
Cohesion: 0.25
Nodes (3): edit_matches(), apply(), MatchModel

### Community 281 - "Community 281"
Cohesion: 0.38
Nodes (3): hidden_columns(), leaks(), requires_cost()

### Community 282 - "Community 282"
Cohesion: 0.43
Nodes (3): events(), reconcile(), record_in_tx()

### Community 283 - "Community 283"
Cohesion: 0.48
Nodes (5): prepare(), Preview, Recipient, recipients(), _request()

### Community 284 - "Community 284"
Cohesion: 0.38
Nodes (3): is_complete(), run_first_setup(), SetupError

### Community 289 - "Community 289"
Cohesion: 0.38
Nodes (5): export_xlsx(), band(), put(), text_height(), _spreadsheet_logo()

### Community 293 - "Community 293"
Cohesion: 0.60
Nodes (5): cash_closings, cash_closings_date, cash_closings_no_delete, cash_closings_no_update, cash_closings_one_per_date

### Community 295 - "Community 295"
Cohesion: 0.40
Nodes (3): account_choices(), param_choices(), vat()

### Community 296 - "Community 296"
Cohesion: 0.47
Nodes (3): get(), put(), put_preference()

### Community 298 - "Community 298"
Cohesion: 0.40
Nodes (3): EmailDocumentPicker, open_documents(), open_ref()

### Community 300 - "Community 300"
Cohesion: 0.70
Nodes (4): customer_receipts, customer_receipts_no_delete, customer_receipts_no_update, idx_customer_receipts_customer

### Community 301 - "Community 301"
Cohesion: 0.70
Nodes (4): customer_deposits, customer_deposits_no_delete, customer_deposits_no_update, idx_customer_deposits_customer

## Knowledge Gaps
- **137 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `PosPage` connect `Community 169` to `Community 3`, `Community 5`, `Community 135`, `Community 267`, `Community 11`, `Community 275`, `Community 276`, `Community 278`, `Community 168`, `Community 59`, `Community 64`, `Community 198`, `Community 201`, `Community 87`, `Community 216`, `Community 217`, `Community 227`, `Community 231`, `Community 240`, `Community 242`, `Community 250`?**
  _High betweenness centrality (0.059) - this node is a cross-community bridge._
- **Are the 114 inferred relationships involving `WhatsAppError` (e.g. with `_run()` and `configured_message()`) actually correct?**
  _`WhatsAppError` has 114 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.05090909090909091 - nodes in this community are weakly interconnected._
- **Why does `MainWindow` connect `Community 27` to `Community 97`, `Community 36`, `Community 100`, `Community 5`, `Community 232`, `Community 76`, `Community 109`, `Community 141`, `Community 47`, `Community 16`, `Community 209`, `Community 241`, `Community 115`, `Community 145`, `Community 147`, `Community 117`, `Community 286`?**
  _High betweenness centrality (0.038) - this node is a cross-community bridge._
- **Are the 7 inferred relationships involving `Modal` (e.g. with `Notice` and `edit_need()`) actually correct?**
  _`Modal` has 7 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.05982905982905983 - nodes in this community are weakly interconnected._
- **Why does `Modal` connect `Community 7` to `Community 0`, `Community 128`, `Community 258`, `Community 259`, `Community 130`, `Community 5`, `Community 262`, `Community 8`, `Community 9`, `Community 13`, `Community 144`, `Community 274`, `Community 19`, `Community 278`, `Community 280`, `Community 155`, `Community 156`, `Community 158`, `Community 290`, `Community 37`, `Community 166`, `Community 167`, `Community 298`, `Community 299`, `Community 44`, `Community 45`, `Community 47`, `Community 303`, `Community 307`, `Community 182`, `Community 184`, `Community 187`, `Community 62`, `Community 77`, `Community 79`, `Community 82`, `Community 84`, `Community 89`, `Community 220`, `Community 228`, `Community 232`, `Community 234`, `Community 235`, `Community 109`, `Community 241`, `Community 243`, `Community 116`, `Community 127`?**
  _High betweenness centrality (0.032) - this node is a cross-community bridge._