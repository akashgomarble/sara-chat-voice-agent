# 02 — Finance knowledge base for Sara (research, as of 2026-12-14)

Goal: Sara must be **right about money** (correct rates, limits and dates, with sources we can stand behind, and no "ask your CA" brush-off) and must compute **EMI right every time**. This doc covers the sources, a draft fact table, the EMI spec with test vectors, the KB design choice, and the fallback behaviour.

Verification legend used below:
- **V1**: read on the primary/official page (RBI, PIB, CBIC/GST Council, a ministry or scheme site) during this research.
- **V2**: confirmed by at least two consistent secondary sources (tax portals, banks, news), with the primary URL listed but its text not read in full.
- **UNVERIFIED**: from memory, or the sources conflicted. Do not ship these facts without a manual check.

Caveat on fetching: `taxinformation.cbic.gov.in` failed TLS certificate verification from this machine, and some gstcouncil.gov.in PDFs came back as binary. Rule 7, Rule 46 and Rule 62 were therefore confirmed through secondary sources (V2). Open those URLs in a browser before the demo.

---

## 1. Big changes a 2024-era model will get wrong (put these in the system prompt as "do not trust your memory")

1. **The repo rate is 6.00%, and rates are rising.** On 4 Dec 2026 the MPC raised the repo rate by 50 bps to 6.00% (SDF 5.75%, MSF and Bank Rate 6.25%). Stance: "calibrated tightening". The vote was 5–1, and this cycle has added 75 bps in total. Next MPC meeting: 3–5 Feb 2027. Any model trained up to 2025 will say 5.25–6.5% with an easing bias. (V1: https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116)
2. **GST 2.0 (from 22 Sep 2025).** The main slabs are now **5% and 18%**, plus a **40%** demerit/luxury rate. The 12% and 28% slabs were removed (56th GST Council). The 57th Council meeting (12 Oct 2026) made **no rate changes** and decided that rate changes will now happen **once a year, effective from the start of the next FY**. So slabs should hold at least until 1 Apr 2027. Most 57th-meeting procedural changes also take effect from 1 Apr 2027. (V2: PIB https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/sep/doc202594628401.pdf ; 57th meeting: https://www.drishtiias.com/daily-updates/daily-news-analysis/57th-gst-council-meeting/print_manually, a secondary source. Check the minutes on gstcouncil.gov.in.)
3. **The Income-tax Act, 2025 has been in force since 1 Apr 2026.** Section numbers changed. Presumptive taxation under 44AD/44ADA/44AE moved to **section 58**, and the MSE payment rule 43B(h) moved to **section 37(2)(g)**. FY 2025-26 is still governed by the 1961 Act. Sara should name the scheme ("presumptive scheme, old 44AD, now section 58") so the user is not confused. (V2: https://www.incometaxindia.gov.in/w/section-58-144 ; https://taxguru.in/income-tax/finance-ministry-clarifies-section-43bh-45-day-msme-payment-rule.html)
4. **Credit bureaus get data weekly from 1 Jul 2026, not fortnightly.** The reference dates are the 9th, 16th and 23rd (incremental files) and month-end (full file). Lenders must submit within 4 calendar days, and the month-end file by the 5th of the next month. The RBI amendment directions are dated 4 Dec 2025. The often-quoted "15-day rule" (from 1 Jan 2025) is now superseded. (V1 index: https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=13189 and Id=13180/13186)
5. **No prepayment charges on floating-rate loans** to individuals, and to MSEs for business loans, for loans **sanctioned or renewed on or after 1 Jan 2026** (RBI Pre-payment Charges on Loans Directions, 2025, dated 2 Jul 2025). (V1 index: https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12878)
6. **MSME limits were raised from 1 Apr 2025.** Micro is now ₹2.5 Cr investment / ₹10 Cr turnover. (V2: S.O. 1364(E), 21 Mar 2025)
7. **Scheme limits changed.** MUDRA added Tarun Plus (₹10–20 L, from 24 Oct 2024). The CGTMSE ceiling is now ₹10 Cr (1 Apr 2025). PM SVANidhi loans are now ₹15k / ₹25k / ₹50k and the scheme runs to 31 Mar 2030. **Stand-Up India lapsed on 31 Mar 2025 and was re-approved on ~11 Nov 2026 until 31 Mar 2031.**
8. **RBI consolidation (28 Nov 2025).** About 9,445 circulars were withdrawn and folded into 244 Master Directions. Old circular URLs (KFS 2024, the 2016 free-report circular, the 2023 compensation circular) may now be "withdrawn" even though their substance continues. Cite the circular for *substance* and add a TODO to re-point each one to its consolidated Master Direction. (V1: https://website.rbi.org.in/web/rbi/-/notifications/consolidation-of-regulations-withdrawal-of-circulars)

---

## 2. Authoritative sources (where to cite)

| Domain | Primary source (cite) | Notes |
|---|---|---|
| GST law/rules | https://cbic-gst.gov.in , https://taxinformation.cbic.gov.in (Acts, Rules, notifications) | Rule 46 = tax invoice, Rule 7 = composition rates, Rule 62 = CMP-08/GSTR-4 |
| GST Council decisions | https://gstcouncil.gov.in (minutes; 56th: /sites/default/files/Minutes/minutes_56th_gstcm.pdf) | Rate structure |
| GST portal / taxpayer guides | https://www.gst.gov.in , https://tutorial.gst.gov.in | QRMP, IFF, due dates |
| Rate finder | https://cbic-gst.gov.in/gst-goods-services-rates.html | Do **not** put item-level HSN rates in the KB. Defer to this tool. |
| RBI policy rate | https://rbi.org.in (MPC press release prid=64116) | Changes every ~2 months |
| RBI regulations | https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx | Consolidated Master Directions (Nov 2025) |
| MSME / Udyam | https://udyamregistration.gov.in , https://msme.gov.in | Udyam registration is free, Aadhaar-based, self-declared |
| MUDRA | https://www.mudra.org.in , https://financialservices.gov.in/index.php/pradhan-mantri-mudra-yojana-pmmy , PIB PRID=2069170 | |
| PMEGP | https://www.kviconline.gov.in/pmegpeportal , https://myscheme.gov.in/schemes/pmegp | |
| CGTMSE | https://www.cgtmse.in , fee page https://cgtmse.in/Home/VS/47 | |
| PM SVANidhi | https://pmsvanidhi.mohua.gov.in , Cabinet PR 27 Aug 2025 | |
| Stand-Up India | https://www.standupmitra.in , DD News 11 Nov 2026 | |
| Income tax | https://www.incometaxindia.gov.in (section 58 pages) | IT Act 2025 |
| Credit bureaus | https://www.cibil.com , https://www.experian.in , https://www.equifax.co.in , https://www.crifhighmark.com | Free annual report, disputes |
| Myscheme (all govt schemes) | https://www.myscheme.gov.in | Good catch-all citation for "is there a scheme for X" |

---

## 3. Draft fact table (ready to convert to `facts.yaml`)

Volatility classes and refresh cadence:
- **H** (high): re-check at least monthly and before every demo. Sara must say "as of <date>".
- **M** (medium): changes about once a year or at the Budget. Re-check each quarter. Say "as of" when quoting.
- **L** (low): statutory and stable. Re-check twice a year.

| id | fact | value | effective | source | vol | status |
|---|---|---|---|---|---|---|
| rbi.repo_rate | RBI policy repo rate | **6.00%** (raised 50 bps). SDF 5.75%, MSF/Bank Rate 6.25%. Stance: calibrated tightening | 2026-12-04 | https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116 | H (next MPC 2027-02-03..05) | V1 |
| rbi.repo_prev | Previous repo rate | 5.50% (after a 25 bps hike in Oct 2026). Dec 2025 was 5.25% | 2026-10 | news (moneylife, swarajya) | H | V2 |
| rbi.prepay.floating | Prepayment charges, floating-rate loans | Nil for individuals (non-business). Nil for individuals and MSEs on business loans (coverage differs by lender type: e.g. small finance banks/NBFC-ML only up to ₹50 L sanction). Applies to loans sanctioned or renewed on or after 1 Jan 2026. The sanction letter and KFS must state whether prepayment charges apply. Fixed-rate loans: any charge is computed on the amount prepaid | 2026-01-01 | https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12878 | L | V1 (index) / V2 detail. Exact per-lender caps UNVERIFIED |
| rbi.kfs | Key Facts Statement | A KFS is required for all retail and MSME term loans sanctioned on or after 1 Oct 2024. It must show the APR (interest plus all charges, including third-party charges), an APR computation sheet and the amortisation schedule. It is valid ≥3 working days (≥1 day for tenors under 7 days). Charges not in the KFS cannot be levied | 2024-10-01 | https://rbi.org.in/scripts/NotificationUser.aspx?Id=12663 (now folded into consolidated MDs) | L | V1 (index) |
| rbi.digital_lending | Digital lending | RBI (Digital Lending) Directions 2025 (8 May 2025): digitally signed KFS before the loan; cooling-off ≥1 day to exit without penalty (only the disclosed processing fee can be kept); loan flows lender↔borrower account directly; lenders' apps listed in the RBI DLA directory (from 15 Jun 2025) | 2025-05-08 | https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12848 | L | V2 |
| rbi.dla_check | "Is this loan app legit?" | Check the RBI DLA directory on rbi.org.in. The app must be linked to an RBI-regulated lender | 2025-07 | RBI website | M | V2 (exact page URL UNVERIFIED) |
| cic.free_report | Free credit report | Each of the 4 bureaus must give one free full credit report, including the score, per calendar year | 2017-01-01 | https://rbi.org.in/Commonperson/english/Scripts/Notification.aspx?Id=1884 | L | V1 |
| cic.bureaus | RBI-licensed credit bureaus | TransUnion CIBIL, Experian, Equifax, CRIF High Mark | — | RBI draft directions https://rbi.org.in/scripts/BS_ViewREwiseDraftDirections.aspx?id=212 | L | V1 |
| cic.score_range | Score range | CIBIL 300–900. Experian, Equifax and CRIF also report on a 300–900 scale. "Good" is commonly 750+ but this is **lender-specific**, so say "most lenders prefer 750+" | — | https://www.cibil.com/freecibilscore | L | V2 for CIBIL. UNVERIFIED for the other three |
| cic.reporting_freq | How fast a repaid loan shows up | Lenders report weekly from 1 Jul 2026: incremental files as of the 9th, 16th and 23rd, a full file at month-end, each within 4 calendar days (month-end file by the 5th of next month). Worst case is ~1–2 weeks plus bureau processing | 2026-07-01 | https://www.rbi.org.in/scripts/NotificationUser.aspx?Id=13189 | M | V1 (index) / V2 |
| cic.reporting_prev | Old rule (do not quote as current) | Fortnightly (15th and month-end, within 7 days) from 1 Jan 2025 to 30 Jun 2026 | superseded | RBI Aug 2024 PR | — | V2 |
| cic.dispute_tat | Dispute resolution | The complaint must be resolved within **30 calendar days** (lender up to 21 days to send corrected data, bureau 9 days) | 2024-04-26 | https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12554 | L | V1 (index) / V2 |
| cic.compensation | Compensation for delay | **₹100 per calendar day** beyond 30 days, shared between lender and bureau in proportion to the delay. Credited within 5 working days. If denied, escalate to the RBI Ombudsman (cms.rbi.org.in) | 2024-04-26 | same as above, https://www.cibil.com/framework-for-compensation | L | V2 (the 5-day credit detail is UNVERIFIED) |
| cic.alerts | Borrower alerts | Lenders must tell the borrower before reporting a default, and bureaus must alert people (SMS/email) when their report is accessed | 2024 | RBI CIC customer-service circular (Oct 2023) | L | UNVERIFIED |
| gst.slabs | GST rate structure | 0% (exempt), **5%** (merit), **18%** (standard), **40%** (demerit/luxury: pan masala, tobacco, high-end cars, aerated drinks, etc.). Special rates such as 0.25% and 3% (diamonds, gold) continue. 12% and 28% abolished | 2025-09-22 | PIB doc (above), https://cbic-gst.gov.in/gst-goods-services-rates.html | M (annual from FY27) | V2 |
| gst.annual_rate_cycle | When rates can next change | The 57th Council (12 Oct 2026) decided rate changes are decided yearly and apply from 1 Apr of the next FY. No changes were made at the 57th meeting | 2026-10-12 | drishtiias (secondary). Minutes on gstcouncil.gov.in | M | V2 (single source, so treat as UNVERIFIED until the minutes are read) |
| gst.cess | Compensation cess | Ended for most goods with GST 2.0. Tobacco stayed on the old 28% plus cess until the cess loans are repaid; current status UNVERIFIED | — | — | M | UNVERIFIED |
| gst.reg.goods | Registration threshold, goods only | ₹40 L aggregate turnover (intra-state). **Not available in** Arunachal, Manipur, Meghalaya, Mizoram, Nagaland, Puducherry, Sikkim, Telangana, Tripura and Uttarakhand, nor to suppliers of ice cream, pan masala or tobacco | 2019-04-01 | Notification 10/2019-CT (gstcouncil.gov.in) | L | V2 |
| gst.reg.services | Registration threshold, services or mixed | ₹20 L | 2017 | CGST Act s.22 | L | V2 |
| gst.reg.special | Special category states (s.22 proviso) | ₹10 L in Manipur, Mizoram, Nagaland, Tripura. Some sources list ₹20 L for goods in some NE states, so they conflict | 2019-02-01 | CGST Act s.22 | L | V2 for ₹10 L. NE goods limits UNVERIFIED |
| gst.reg.mandatory | Must register regardless of turnover | Inter-state supply of goods, e-commerce sellers (mostly), casual taxable persons, reverse charge, etc. (CGST s.24) | — | CGST Act s.24 | L | V2 (exceptions for small e-com sellers since 2023 UNVERIFIED) |
| gst.comp.limit | Composition scheme limit | Goods/restaurants: ₹1.5 Cr previous-FY turnover (₹75 L in specified NE/hill states). Services (s.10(2A)): ₹50 L | 2019-04-01 | Notification 14/2019-CT, 2/2019-CT(Rate) | L | V2 |
| gst.comp.rates | Composition rates (total CGST+SGST) | Manufacturers 1%, traders 1% (of taxable turnover), restaurants (no alcohol) 5%, services under s.10(2A) 6%. Cannot charge GST to the customer, cannot claim ITC, must issue a "bill of supply" | 2018-01-01 / 2019-04-01 | CGST Rule 7 | L | V2 |
| gst.comp.excluded | Who cannot opt for composition | Inter-state outward suppliers, e-commerce sellers via operators collecting TCS (relaxed for goods from Oct 2023: UNVERIFIED), ice cream / pan masala / tobacco manufacturers, non-resident and casual taxable persons | — | CGST s.10 | L | V2 / partly UNVERIFIED |
| gst.cmp08 | CMP-08 (composition quarterly payment) | 18th of the month after the quarter (Apr-Jun → 18 Jul, etc.) | — | CGST Rule 62 | M (extensions happen) | V2 |
| gst.gstr4 | GSTR-4 (composition annual return) | **30 June** after FY end (was 30 April until FY 2023-24) | FY 2024-25 onward | Notification 12/2024-CT (10 Jul 2024) https://www.gstcouncil.gov.in/sites/default/files/2024-09/central-tax-12-2024-11072024.pdf | M | V2 |
| gst.gstr1 | GSTR-1 | Monthly filers: 11th of next month. QRMP: 13th of the month after the quarter. Optional IFF for B2B invoices in months 1–2 by the 13th | — | CGST Rule 59, gst.gov.in | M | V2 (11th). 13th UNVERIFIED in a primary source |
| gst.gstr3b | GSTR-3B | Monthly: 20th of next month. QRMP: **22nd** (Category X states incl. MP, Maharashtra, Gujarat, Karnataka, TN, Kerala, AP, Telangana, Chhattisgarh, Goa, some UTs) or **24th** (others incl. UP, Bihar, Delhi, Punjab, Rajasthan, WB) | — | Notification 82-83/2020-CT | M | V2 for 20/22/24. **State split UNVERIFIED**, so check before quoting the state |
| gst.qrmp | QRMP eligibility | Previous-FY aggregate turnover ≤ ₹5 Cr. Tax paid monthly via PMT-06 by the 25th for months 1–2 (fixed-sum 35% or self-assessment method) | 2021-01-01 | https://tutorial.gst.gov.in/userguide/returns/FAQs_change_profile.htm | L | V2 |
| gst.late_fee | Late fee (GSTR-3B/GSTR-1) | ₹50/day (₹25 CGST + ₹25 SGST). Nil return ₹20/day. Caps per return: nil ₹500; turnover ≤ ₹1.5 Cr ₹2,000; ₹1.5–5 Cr ₹5,000; > ₹5 Cr ₹10,000 | 2021-06-01 | Notifications 19/2021 & 20/2021-CT https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-19-central-tax-english-2021.pdf | L | V2 (sources disagree on which notification carries which number) |
| gst.interest | Interest on late tax | 18% p.a. on tax paid late (net cash liability) under CGST s.50(1). 24% on wrongly availed and utilised ITC (s.50(3)) | — | CGST Act s.50 | L | V2 (18%). 24% from memory, UNVERIFIED |
| gst.einvoice | E-invoicing | Mandatory if aggregate turnover in **any FY since 2017-18** > ₹5 Cr (B2B and exports) | 2023-08-01 | Notification 10/2023-CT | L | V2 |
| gst.einvoice_30d | E-invoice 30-day reporting | AATO ≥ ₹10 Cr: the IRP rejects invoices/notes older than 30 days | 2025-04-01 | GSTN advisory https://www.mahagst.gov.in/public/uploads/gstnadvisory/1760531580_293%20Advisory%20Time%20Limit%20for%20Reporting%20e%20Invoice%20on%20the%20IRP%20Portal%20%20Lowering%20of%20Threshold%20to%20AATO%2010%20Crores%20and%20Above.pdf | L | V2 |
| gst.invoice.rule46 | Mandatory tax-invoice fields (Rule 46) | Supplier name, address, GSTIN. Serial number ≤16 chars, unique per FY. Date. Recipient name, address, GSTIN if registered. For unregistered recipients with value > ₹50,000: name, address, state, place of delivery. HSN/SAC. Description. Quantity and unit. Total value; taxable value after discount. Tax rate and amount split CGST/SGST/IGST/cess. Place of supply plus state name (inter-state). Delivery address if different. Whether tax is payable on reverse charge. Signature/digital signature. QR/IRN for e-invoicing taxpayers | — | CGST Rule 46 https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html | L | V2 (page not readable here) |
| gst.invoice.hsn | HSN digits on invoice | AATO ≤ ₹5 Cr: 4 digits (mandatory for B2B, optional for B2C). > ₹5 Cr: 6 digits | 2021-04-01 | Notification 78/2020-CT https://www.gstcouncil.gov.in/sites/default/files/2024-05/notfctn-78-central-tax-english-2020.pdf | L | V2 |
| gst.invoice.bos | Bill of supply | Composition dealers and sellers of exempt goods issue a "bill of supply" (no tax charged) instead of a tax invoice (Rule 49) | — | CGST Rule 49 | L | V2 |
| msme.limits | MSME definition (composite: both tests) | Micro: investment ≤ ₹2.5 Cr **and** turnover ≤ ₹10 Cr. Small: ≤ ₹25 Cr / ≤ ₹100 Cr. Medium: ≤ ₹125 Cr / ≤ ₹500 Cr. Downgraded only if below both limits | 2025-04-01 | S.O. 1364(E) 21-03-2025, https://udyamregistration.gov.in | L | V2 |
| msme.udyam | Udyam registration | Free, online, Aadhaar-based, self-declaration, no documents uploaded; PAN and GSTIN pulled automatically. Beware paid look-alike sites. Retail/wholesale traders can register (for priority-sector lending) | 2020-07-01 | https://udyamregistration.gov.in | L | V2 (trader inclusion details UNVERIFIED) |
| msme.43bh | 45-day payment rule | Buyers can deduct a payment to a **micro or small** enterprise only in the year it is actually paid, if it is paid later than the MSMED Act s.15 limit: **15 days** without a written agreement, at most **45 days** with one. Old 43B(h) (from FY 2023-24) is s.37(2)(g) of the IT Act 2025 from tax year 2026-27. Not applicable to medium enterprises; widely held not to apply to supplies by traders | 2024-04-01 | https://taxguru.in/income-tax/finance-ministry-clarifies-section-43bh-45-day-msme-payment-rule.html | L | V2. Trader exclusion UNVERIFIED |
| msme.samadhaan | Delayed payment recourse | MSME Samadhaan (samadhaan.msme.gov.in). Interest owed at 3× the RBI bank rate, compounded monthly (MSMED s.16) | — | MSMED Act s.16 | L | UNVERIFIED (from memory) |
| mudra.tiers | PM MUDRA tiers | Shishu up to ₹50,000. Kishore ₹50k–₹5 L. Tarun ₹5–10 L. **Tarun Plus ₹10–20 L** (only for those who took and repaid a Tarun loan). Non-farm income-generating activities. No collateral; guaranteed by CGFMU | 2024-10-24 | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2069170 , https://financialservices.gov.in/index.php/pradhan-mantri-mudra-yojana-pmmy | M | V2 (Bajaj page contradicts, so ignore it) |
| mudra.rate | MUDRA interest rate | Not fixed by the scheme; set by the lender per RBI norms | — | mudra.org.in | L | V2 |
| pmegp.limits | PMEGP | Max project cost ₹50 L for manufacturing, ₹20 L for services/business. Subsidy (margin money) 15–35%: general category 15% urban / 25% rural; special categories (SC/ST/OBC/women/minorities/ex-servicemen/PwD/NER/hill/border) 25% urban / 35% rural. Own contribution 10% general, 5% special | 2022-23 (current cycle to FY 2025-26) | https://myscheme.gov.in/schemes/pmegp , https://www.kviconline.gov.in/pmegpeportal | M | V2. **Whether PMEGP was extended past 31 Mar 2026 is UNVERIFIED** |
| cgtmse.ceiling | CGTMSE | Guarantee ceiling ₹10 Cr per borrower (was ₹5 Cr), for guarantees on or after 1 Apr 2025. Collateral-free MSE credit | 2025-04-01 | https://www.cgtmse.in | M | V1 |
| cgtmse.fee | CGTMSE annual guarantee fee | 0.37% (≤ ₹10 L), 0.55% (₹10–50 L), 0.60% (₹50 L–1 Cr), 0.85% (₹1–2 Cr), 1.00% (₹2–5 Cr), 1.10% (₹5–8 Cr), 1.20% (₹8–10 Cr). 10% concession for women, SC/ST, PwD, Agniveer, NER, aspirational districts, ZED-certified | 2025-04-01 | https://cgtmse.in/Home/VS/47 | M | V1 |
| cgtmse.cover | CGTMSE coverage % | 75–85% (higher for micro loans ≤ ₹5 L and for women: commonly cited 85–90%) | — | cgtmse.in CGS-I scheme document | M | **UNVERIFIED** |
| svanidhi | PM SVANidhi (street vendors) | Loans: 1st tranche ₹15,000, 2nd ₹25,000, 3rd ₹50,000. UPI-linked RuPay credit card after repaying the 2nd loan. 7% interest subsidy. Lending period to 31 Mar 2030 | 2025-08-27 | https://www.pmindia.gov.in/en/news_updates/cabinet-approves-restructuring-extension-of-lending-period-beyond-31-12-2024-of-pm-street-vendors-atmanirbhar-nidhi-pm-svanidhi-scheme/ | M | V2 (7% subsidy from memory, UNVERIFIED) |
| standup | Stand-Up India | Loans above ₹10 L up to ₹1 Cr for greenfield enterprises (manufacturing, services, trading, agri-allied) by women and SC/ST entrepreneurs. Up to 85% of project cost. 85% credit guarantee, fee 0.5%. Extended to 31 Mar 2031 (lapsed 31 Mar 2025, re-approved Nov 2026) | 2026-11-11 | https://ddnews.gov.in/en/cabinet-approves-five-year-extension-of-stand-up-india-scheme-targets-2-5-lakh-new-entrepreneurs/ , https://www.standupmitra.in | M | V2 (DD News is govt broadcaster). Note: an exact operational restart date for lending is UNVERIFIED |
| it.presumptive.business | Presumptive (old 44AD → s.58, IT Act 2025) | Turnover ≤ ₹2 Cr, or ≤ ₹3 Cr if cash receipts ≤ 5%. Income deemed 8% of turnover (6% of digital/bank receipts). Resident individual/HUF/firm (not LLP) | IT Act 2025 from TY 2026-27 | https://www.incometaxindia.gov.in/w/section-58-144 | M (Budget, 1 Feb) | V2 |
| it.presumptive.prof | Presumptive (old 44ADA → s.58) | Specified professionals: gross receipts ≤ ₹50 L, or ≤ ₹75 L if cash ≤ 5%. Income deemed 50% | same | same | M | V2 |
| it.advance_tax_presumptive | Advance tax for presumptive filers | Single instalment by 15 March | — | incometaxindia.gov.in | L | UNVERIFIED (unchanged in IT Act 2025?) |
| loan.repo_link | How the repo rate affects a loan | Most bank floating-rate retail/MSE loans are linked to an External Benchmark (EBLR = repo + spread) and must reset at least once every 3 months. So a repo hike shows up in EMI/tenure within ~3 months | 2019-10-01 | RBI EBLR circular (now in consolidated MD) | L | V2 |

Count: 49 rows (37 at V1/V2, the rest partly or fully UNVERIFIED).

**Do NOT put in the KB:** item-level GST rates by HSN (too many items and too volatile; link to the CBIC rate finder instead), bank-specific interest rates, or tax slab calculations (those are out of scope; Sara should say so and point to the official calculator).

---

## 4. EMI: spec, edge cases, test vectors

**Formula (reducing balance, monthly):**
`EMI = P · r · (1+r)^n / ((1+r)^n − 1)`, where `r = annual_rate_% / 12 / 100` and `n` = number of monthly instalments.

Implementation rules (deterministic tool; the LLM never does the arithmetic):
1. Use `Decimal` (or Python float, then round). Validate `P > 0`, `0 ≤ rate < 100`, and `1 ≤ n ≤ 480`.
2. **Rate 0** → `EMI = P / n`. The formula divides by zero here, so this branch is required.
3. **Units.** The rate is always *annual %*. If the user says "1.5% per month" (common with informal and microfinance lenders), convert: annual = 18%. Tenure "3 saal" means 36 months. Always echo the interpreted inputs back ("₹5 lakh, 12% a year, 3 years = 36 months").
4. **Rounding.** Indian banks quote EMI rounded to the nearest rupee, some rounding up. Interest accrues on the paise-level balance, and the **last EMI absorbs the difference** (e.g. ₹5 L @12% 3y: 35 × ₹16,607, then a final ~₹16,613.68). Sara should give the rounded figure and say "the last EMI may differ by a few rupees".
5. **Flat vs reducing.** Flat: `EMI = (P + P·R·years)/n`. Interest is charged on the full principal for the whole tenure. The equivalent reducing (effective) rate is roughly 1.8–1.9× the flat rate. Sara should detect "flat" (also "per month" or "sau rupaye pe do rupaye" phrasing), compute both, and explain plainly: "12% flat is really ~21.5% a year in bank terms." Solve the effective rate by bisection on the EMI formula. Note that the KFS/APR rules require regulated lenders to disclose the APR, so "ask for the KFS/APR" is concrete, useful advice.
6. Also output: total payment = EMI × n, total interest = total − P. Don't produce an amortisation table in chat (too long); offer it.
7. Indian units: 1 lakh = 1,00,000 and 1 crore = 1,00,00,000. Parse "5L", "5 lakh", "5 lac", "पाँच लाख", "50k". Format output in the Indian grouping ₹16,607 / ₹1,00,000.
8. Optional extras: processing fee or GST on fees don't change the EMI but do change the APR. Daily-reducing or ballooned loans are out of scope, and Sara should say so.

**Test vectors** (computed with Python `Decimal`, prec=50):

| P (₹) | annual % | n (months) | exact EMI | rounded EMI | total paid | total interest |
|---|---|---|---|---|---|---|
| 5,00,000 | 12 | 36 | 16,607.154906 | **16,607** | 5,97,857.58 | 97,857.58 |
| 10,00,000 | 10.5 | 60 | 21,493.900378 | **21,494** | 12,89,634.02 | 2,89,634.02 |
| 1,00,000 | 0 | 12 | 8,333.333333 | **8,333** (last 8,337) | 1,00,000.00 | 0 |
| 1,00,000 | 12 | 1 | 1,01,000.000000 | **1,01,000** | 1,01,000.00 | 1,000.00 |
| 50,00,000 | 8.5 | 240 | 43,391.161668 | **43,391** | 1,04,13,878.80 | 54,13,878.80 |
| 2,00,000 | 18 | 24 | 9,984.820394 | **9,985** | 2,39,635.69 | 39,635.69 |
| 50,000 | 24 | 12 | 4,727.979831 | **4,728** | 56,735.76 | 6,735.76 |
| 3,00,000 | 15 | 36 | 10,399.598551 | **10,400** | 3,74,385.55 | 74,385.55 |

Flat-rate vectors:

| P | flat % | n | flat EMI | equivalent reducing annual rate |
|---|---|---|---|---|
| 1,00,000 | 12 | 12 | 9,333.33 | **21.46%** |
| 5,00,000 | 12 | 36 | 18,888.89 | **21.20%** |
| 2,00,000 | 15 | 24 | 10,833.33 | **26.58%** |

Property tests to add: EMI × n ≥ P (equal only when rate = 0); EMI is monotonic in the rate and in P; n = 1 gives EMI = P·(1+r); and a round-trip check that amortising the exact EMI leaves a balance within ±₹0.01 after n periods.

Eval angle: phrase each vector in English, Hindi and Hinglish ("5 lakh ka loan 12% pe 3 saal, EMI kitni?"), and assert that the tool was called and the number in the reply equals the tool output. Grade the number by **regex match against the tool result**, not by an LLM judge.

---

## 5. KB design: curated versioned fact file vs RAG

**Recommendation: a curated, versioned `facts.yaml`, served to the model through a lookup tool, with RAG only as an optional, clearly labelled fallback. For a 12-hour take-home, skip RAG entirely.**

Why this fits the brief's "stand behind" requirement and the "what is guaranteed and how do they know" criterion:

| Criterion | Curated facts file | RAG over scraped docs |
|---|---|---|
| Can we say *exactly* what Sara knows? | Yes. Every fact is a reviewed row with a value, source URL, `as_of` and `verified_by` | No. The "knowledge" is whatever chunk retrieval returns, and stale or conflicting pages (old 25 L PMEGP limits, 2% composition rate, the fortnightly bureau rule) are retrieved alongside current ones. This research found secondary pages contradicting official ones for MUDRA, PMEGP and composition |
| Freshness control | `as_of` and `review_by` per fact. A CI test fails when `review_by < today`. Volatile facts (repo rate) are visibly dated in answers | Implicit. A scrape date is not a fact date, and RBI circulars were mass-withdrawn in Nov 2025 |
| Testability | Every fact gets an eval: ask in 3 languages and assert the value and citation appear. 100% coverage is possible (~50 facts) | Retrieval quality has to be measured statistically; you can't guarantee the answer |
| Hallucination guard | The tool returns structured `{value, source, as_of}`. A post-check verifies every ₹ figure, % or date in Sara's reply appears in a tool result from this turn (or the EMI tool) | Harder: numbers come from free text |
| Effort | ~50 rows, hand-checked (this doc is the seed) | Scraping, chunking, embeddings, a vector DB: hours spent on plumbing, not correctness |
| Voice latency | One in-memory dict lookup (<1 ms) | Embedding plus vector search adds latency on a call |

Suggested schema:

```yaml
- id: rbi.repo_rate
  topic: [loans, interest, rbi]
  question_patterns: ["repo rate", "RBI rate", "rate badha", "byaj dar"]
  value: "6.00%"
  detail: "Raised 50 bps on 4 Dec 2026; SDF 5.75%, MSF 6.25%. Stance: calibrated tightening."
  effective_from: 2026-12-04
  as_of: 2026-12-14          # date we last verified
  review_by: 2027-02-06      # day after next MPC
  volatility: high           # high → Sara must say "as of <date>"
  source: {name: "RBI press release", url: "https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116"}
  status: verified_primary   # verified_primary | verified_secondary | unverified (never served)
  say_hi: "RBI ne 4 Dec 2026 ko repo rate 6% kar diya…"   # optional pre-approved phrasing
```

Serving pattern:
- Tool `lookup_fact(query | ids)` uses keyword/alias matching over `topic` and `question_patterns` (the set is ~50 rows, so no embeddings needed). It returns at most 5 facts.
- Only `status != unverified` facts are served. Unverified rows stay in the file as TODOs.
- The system prompt says money numbers (rates, limits, dates, fees) may only come from `lookup_fact` or `calc_emi` output in this turn. Facts with `volatility: high|medium` must be said with "as of <month year>".
- Add a **post-generation guard**: regex-extract `₹…`, `…%`, `lakh/crore` amounts and dates from the draft reply, and check each against the tool outputs of the turn. On a mismatch, regenerate once, then fall back to a templated answer. This is the clearest answer to "what is guaranteed and how do they know".
- Version the file in git. Put `kb_version` and the list of fact ids used in each turn's log/trace, so any answer can be traced to a reviewed row.

---

## 6. When the KB doesn't have the answer (honest but helpful, no "ask your CA")

Principles:
1. **Say plainly that you don't have a verified figure**, and never invent a number.
2. **Still help**: give the *shape* of the answer (what it depends on), the **official place to check** (a specific URL or office), and the **exact question to ask** a banker or tax officer. Offer a next step Sara *can* do (EMI maths, a checklist, a reminder).
3. Point to **primary tools**: CBIC rate finder for an item's GST rate, the GST portal "Search HSN", the bank's KFS/APR, the RBI DLA directory, myscheme.gov.in, MSME Samadhaan, cms.rbi.org.in for complaints.
4. If the question is genuinely professional (litigation, a notice reply, an audit), "a CA could help" is fine *after* real help. It must never replace the help.
5. Keep it to 1–3 short sentences in the user's language, warm and not robotic.

Templates:
- *GST rate on a specific item (not in KB):* "Pakka rate mere paas verified nahi hai, aur galat bataana theek nahi. Sept 2025 ke baad zyaadatar cheezein 5% ya 18% mein hain. Exact rate CBIC ki rate-finder site pe HSN daal ke 1 minute mein mil jaayega. Item ka naam batao, main HSN dhoondhne mein madad karti hoon?"
- *A bank's current loan rate:* "Har bank ka rate alag hota hai aur badalta rehta hai, toh main andaaza nahi lagaungi. Bank se KFS maangiye, usmein APR likha hota hai, sab charges milake. Woh number bhejiye, main EMI aur total byaj nikaal deti hoon."
- *A stale fact past its `review_by`:* "Last time I checked (Dec 2026) it was 6%, but RBI may have changed it since. Worth a quick look at rbi.org.in."
- *Out of scope (income-tax slab computation):* "Poora tax calculation main abhi nahi karti, par presumptive scheme (purana 44AD) ka rule bata sakti hoon: ₹2 crore tak turnover pe 8% (digital receipts pe 6%) income maani jaati hai. Income tax department ki site pe calculator bhi hai."

---

## 7. Open items before the demo (UNVERIFIED list)

- GST: the state split for the GSTR-3B 22nd/24th dates; the 13th date for quarterly GSTR-1/IFF; compensation cess and tobacco status after GST 2.0; the 57th Council minutes (annual rate cycle); the exact Rule 46 text (CBIC site failed TLS here, so open it in a browser).
- CGTMSE coverage percentages by category.
- Whether PMEGP was continued beyond FY 2025-26, and its current guidelines.
- Experian/Equifax/CRIF score scales, and the CIC alert/notification rules.
- The 43B(h) / s.37(2)(g) trader exclusion; MSMED s.16 interest (3× bank rate).
- The final RBI consolidated Master Direction IDs replacing the KFS, free-report, compensation and EBLR circulars.
- Advance tax for presumptive filers under the IT Act 2025.
