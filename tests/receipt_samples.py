"""Thirty made-up receipts and invoices with what a person would read off each one.

An empty string is a value nobody could be sure of.

The first fifteen are laid out the American way and the rest the European way. Some read
like text taken from a PDF, where labels and amounts end up in separate blocks.
"""

# name -> (date, amount, vendor, text)
SAMPLES = {
    "us bakery till": ("2026-03-04", "14.31", "HARBOR LANE BAKERY", """
        HARBOR LANE BAKERY
        Store #0412
        218 Harbor Lane
        Portsville, OH 43999
        (555) 010-4477

        03/04/2026  08:12 AM   Reg 2   Cashier: Dana

        2 Butter croissant        7.50
        1 Drip coffee LG          3.75
        1 Banana bread slice      2.00

        SUBTOTAL                 13.25
        SALES TAX 8.0%            1.06
        TOTAL                   $14.31

        VISA ************0042   $14.31
        CHANGE                    0.00
        THANK YOU! PLEASE COME AGAIN
        """),
    "us hardware store": ("2026-11-15", "1284.60", "Tamarack Hardware & Lumber", """
        Tamarack Hardware & Lumber
        1450 County Road 9, Birchfield, WI 54999
        www.tamarack-hardware.example

        Date: 11/15/2026     Time: 4:41 PM
        Trans: 20391-7

        Deck boards 5/4x6x12   40 @ 27.98    1,119.20
        Deck screws 5 lb        2 @ 34.99       69.98

        Merchandise            1,189.18
        Tax                       95.42
        Total                 $1,284.60
        Return by 02/13/2027 with this receipt.
        """),
    "us web hosting invoice": ("2026-02-28", "240.00", "Cobalt Finch Hosting, Inc.", """
        INVOICE

        Cobalt Finch Hosting, Inc.
        77 Signal Street, Suite 300
        Denford, CO 80999

        Bill to:
        Priya Nakashima
        Lantern Row Studio LLC
        12 Mill Court
        Denford, CO 80998

        Invoice number: CFH-2026-0228
        Invoice date: February 28, 2026
        Due date: March 30, 2026

        Business plan, March 1, 2026 to February 28, 2027     $240.00

        Total: $240.00
        Amount due: $240.00
        """),
    "us invoice in pdf blocks": ("2026-05-11", "918.00", "Blue Heron Plumbing LLC", """
        Blue Heron Plumbing LLC
        9 Dockside Way
        Marrow Bay, OR 97999

        Invoice number
        Invoice date
        Due date

        BH-20714
        May 11, 2026
        June 10, 2026

        Subtotal
        Tax
        Total

        $850.00
        $68.00
        $918.00
        """),
    "us restaurant with a tip": ("2026-07-02", "61.48", "The Copper Skillet", """
        The Copper Skillet
        301 E Main St
        Alder Falls, MT 59999

        Server: Miguel     Table 14
        07/02/26 7:55 PM

        Trout special       24.00
        Short rib           27.00
        Subtotal            51.00
        Tax                  1.48
        Tip                  9.00
        Total               61.48
        """),
    "us online order": ("2026-12-01", "57.89", "Paper Lantern Books LLC", """
        Order Confirmation
        Order #PL-88120
        Order placed: December 1, 2026

        Sold by: Paper Lantern Books LLC

        The Quiet Orchard (hardcover)    $28.00
        A Field Guide to Kites           $24.50
        Item(s) Subtotal:                $52.50
        Shipping & handling:              $4.99
        Discount:                        -$3.60
        Estimated tax:                    $4.00
        Grand Total:                     $57.89

        Arriving December 6, 2026
        Ship to: Owen Vasquez, 5 Ridge Rd, Elmhaven, GA 30999
        """),
    "us pharmacy, nothing says which number is the month": ("", "22.17", "Willowbrook Pharmacy", """
        *** Willowbrook Pharmacy ***
        Store 118
        TEL 555-010-7781
        01-09-2026 11:03AM
        Bandage assorted      6.49
        Cough drops           3.29
        Vitamin D3           11.00
        TAX                   1.39
        BALANCE              22.17
        CASH                 25.00
        CHANGE                2.83
        """),
    "us fuel": ("2026-08-19", "46.12", "Junction 12 Fuel Stop", """
        Welcome to Junction 12 Fuel Stop
        8800 State Hwy 40
        Dry Creek, NV 89999

        DATE 08/19/2026 16:20
        PUMP 06  REGULAR
        GALLONS      12.468
        PRICE/GAL    $3.699
        FUEL TOTAL   $46.12

        CREDIT       $46.12
        """),
    "us contractor, named month, dotted lines": ("2026-10-05", "3150.00", "Rosa Delgado Landscaping", """
        Rosa Delgado Landscaping
        rosa@delgado-landscaping.example

        Receipt
        Received from: Haruto Lindqvist
        Date of issue: Oct 5, 2026
        Spring and fall cleanup......................$2,400.00
        Mulch, 12 yards...............................$750.00
        Total amount.................................$3,150.00
        Paid by check 1108
        """),
    "us card receipt, paid date": ("2026-04-22", "19.00", "Tidewater Notes", """
        Receipt from Tidewater Notes

        Receipt number  2291-5530
        Date paid       April 22, 2026
        Payment method  Card ending 0077

        Tidewater Notes Pro
        Apr 22 - May 22, 2026        $19.00

        Total                        $19.00
        Amount paid                  $19.00

        Questions? help@tidewaternotes.example
        """),
    "us parking, one amount": ("2026-06-30", "18.00", "Beacon Street Garage", """
        Beacon Street Garage
        #7
        ENTRY 06/30/26 09:02
        PAID  06/30/26 17:44
        $18.00
        THANK YOU
        """),
    "us utility bill": ("2026-09-03", "132.75", "Prairie Lights Electric Cooperative", """
        Prairie Lights Electric Cooperative
        P.O. Box 551, Sorrel, KS 67999

        Statement date: 09/03/2026
        Billing period: 08/01/2026 - 08/31/2026
        Account 44-10932

        Previous balance          $118.20
        Payment received          -$118.20
        Energy charge 911 kWh     $121.10
        Taxes and fees             $11.65
        Total amount due          $132.75
        Due by 09/24/2026
        """),
    "us refund": ("2026-02-14", "-39.99", "Northgate Outfitters", """
        Northgate Outfitters
        22 Northgate Mall, Fairmont, NY 14999
        02/14/2026 13:15
        RETURN
        Trail cap, green       -36.86
        Tax                     -3.13
        Total                 -$39.99
        Credit to card         -39.99
        """),
    "us veterinary clinic table": ("2026-03-17", "1062.45", "Three Pines Animal Clinic", """
        Three Pines Animal Clinic
        640 Orchard Blvd, Glenrock, PA 15999

        Invoice No     Date           Terms
        30418          03/17/2026     Due on receipt

        Description              Qty     Price      Amount
        Dental cleaning          1       $685.00    $685.00
        Extraction               2       $155.00    $310.00
        Take-home medication     1       $67.45     $67.45

        Invoice total                               $1,062.45
        """),
    "us school shop, year first": ("2026-08-08", "73.20", "Maple Hollow Uniforms", """
        Maple Hollow Uniforms
        2026-08-08 10:31
        Polo, navy, youth M   3 x 18.00   54.00
        Belt                  1 x 14.00   14.00
        Sub Total                         68.00
        Sales Tax                          5.20
        TOTAL DUE                         73.20
        TENDERED                          80.00
        CHANGE DUE                         6.80
        """),

    "uk cafe": ("2026-04-03", "11.40", "The Tin Teapot", """
        The Tin Teapot
        6 Weir Street, Lowmarsh LM4 2QT
        VAT No. GB 000 0000 00

        03/04/2026 15:20
        Cream tea x2        9.90
        Oat milk            1.50
        Total              £11.40
        Includes VAT at 20%  £1.90
        """),
    "uk tradesman": ("2026-01-21", "1560.00", "Fennimore Roofing Ltd", """
        Fennimore Roofing Ltd
        Unit 3, Quarry Lane, Thornby TH1 9ZZ

        INVOICE 0093
        Invoice to: Mrs A Okonkwo
        18 Priory Close
        Thornby

        Invoice date: 21/01/2026
        Payment due: 20/02/2026

        Replace ridge tiles     £1,300.00
        Total net               £1,300.00
        VAT 20%                   £260.00
        Total inc. VAT          £1,560.00
        """),
    "german bakery till": ("2026-03-12", "8.45", "Backhaus Lindenhof", """
        Backhaus Lindenhof
        Lindenallee 14
        01999 Neudorf
        Tel. 0999 123456

        Roggenbrot 750g        4,95 A
        Laugenbrezel  2 x 1,75 3,50 A
        SUMME            EUR   8,45
        BAR                   10,00
        Rückgeld               1,55
        inkl. 7% MwSt          0,55
        12.03.2026  07:48  Bon-Nr. 5521
        """),
    "german invoice": ("2026-05-04", "1190.00", "Sternfeld Elektrotechnik GmbH", """
        Sternfeld Elektrotechnik GmbH · Werkstr. 8 · 02999 Altmühle

        Frau
        Jule Brandner
        Gartenweg 3
        02998 Altmühle

        Rechnung Nr. 2026-118
        Rechnungsdatum: 04.05.2026
        Leistungszeitraum: 20.04.2026 - 24.04.2026

        Nettobetrag                1.000,00 €
        zzgl. 19 % MwSt              190,00 €
        Gesamtbetrag               1.190,00 €

        Zahlbar bis 18.05.2026 ohne Abzug.
        """),
    "german handwritten month": ("2026-12-02", "64.90", "Buchhandlung Feder & Tinte", """
        Buchhandlung Feder & Tinte
        Inh. K. Morgenrot
        Marktplatz 2, 03999 Seeburg

        Quittung
        Seeburg, den 2. Dezember 2026
        3 Bücher                    64,90 €
        Gesamt inkl. MwSt           64,90 €
        """),
    "french supermarket": ("2026-07-09", "37.62", "Marché des Tilleuls", """
        Marché des Tilleuls
        4 place des Tilleuls
        99120 Valbrune
        Tél. 09 99 00 00 01

        09/07/2026  18:32  Caisse 3

        Pommes Gala        3,20
        Fromage de brebis 14,90
        Vin rouge         19,52
        TOTAL TTC         37,62 €
        dont TVA           4,31 €
        CB                37,62 €
        """),
    "french invoice": ("2026-09-15", "2340.00", "Atelier Moreau-Vidal SARL", """
        Atelier Moreau-Vidal SARL
        27 rue du Canal, 99340 Pontclair
        SIRET 000 000 000 00000

        FACTURE N° F-2026-041
        Date de facturation : 15 septembre 2026
        Date d'échéance : 15 octobre 2026

        Facturé à
        Mme Inès Carpentier
        8 impasse des Lilas
        99341 Pontclair

        Total HT                1 950,00 €
        TVA 20 %                  390,00 €
        Total TTC               2 340,00 €
        Net à payer             2 340,00 €
        """),
    "spanish bar": ("2026-08-05", "23.80", "Bar La Golondrina", """
        Bar La Golondrina
        C/ del Pozo 11
        99870 Villaseca
        NIF 00000000T

        Factura simplificada 00417
        Fecha: 05/08/2026   Hora: 14:12

        2 Menú del día     22,00
        1 Café solo         1,80
        TOTAL              23,80 €
        IVA incluido 10%    2,16
        """),
    "spanish invoice": ("2026-10-30", "605.00", "Imprenta Tres Ríos S.L.", """
        Imprenta Tres Ríos S.L.
        Polígono Norte, nave 6
        99650 Montalbo

        FACTURA
        Número: 2026/77
        Fecha de factura: 30-10-2026
        Vencimiento: 29-11-2026
        Cliente:
        Asociación Vega Alta

        Base imponible       500,00 €
        IVA 21%              105,00 €
        Total factura        605,00 €
        """),
    "italian receipt": ("2026-06-18", "46.50", "Trattoria del Mulino", """
        Trattoria del Mulino
        Via del Mulino 9
        99015 Borgofiorito
        P. IVA 00000000000

        DOCUMENTO COMMERCIALE
        Coperto x2             4,00
        Primo x2              22,00
        Secondo               20,50
        TOTALE COMPLESSIVO    46,50
        di cui IVA             4,23
        Pagamento elettronico 46,50
        18/06/2026 21:47
        """),
    "italian invoice": ("2026-11-06", "732.00", "Officine Serravento S.r.l.", """
        Officine Serravento S.r.l.
        Strada Bassa 40, 99044 Collechiaro

        Fattura n. 212
        Data fattura: 6 novembre 2026
        Scadenza: 6 dicembre 2026

        Imponibile        € 600,00
        IVA 22%           € 132,00
        Totale fattura    € 732,00
        """),
    "dutch invoice": ("2026-02-03", "484.00", "Fietsatelier Zonnedijk B.V.", """
        Fietsatelier Zonnedijk B.V.
        Havenkade 21
        9999 ZZ Westerbrug
        KvK 00000000

        Factuurnummer: 2026-0031
        Factuurdatum: 03-02-2026
        Vervaldatum: 05-03-2026

        Subtotaal            € 400,00
        BTW 21%              €  84,00
        Totaal te betalen    € 484,00
        """),
    "portuguese receipt": ("2026-05-27", "15.70", "Pastelaria Aurora", """
        Pastelaria Aurora
        Rua das Oliveiras 3
        9999-001 Vila Serena
        NIF 000000000

        Fatura simplificada FS 1/2204
        Data: 27/05/2026
        6 Pastel de nata     8,70
        2 Meia de leite      7,00
        Total               15,70 €
        """),
    "swiss invoice": ("2026-04-08", "2461.35", "Bergquell Schreinerei AG", """
        Bergquell Schreinerei AG
        Dorfstrasse 5
        9999 Oberfluh

        Rechnung
        Datum: 08.04.2026
        Einbauschrank Eiche       CHF 2'276.90
        MwSt 8,1%                 CHF   184.45
        Rechnungsbetrag           CHF 2'461.35
        """),
    "irish train ticket, short month": ("2026-03-28", "34.99", "Kestrel Coaches", """
        Kestrel Coaches
        Receipt no. KC77120
        Booked 28-Mar-2026
        Adult return, Ballyfenn to Carrowmore
        Travel date 11-Apr-2026
        Fare  €34.99
        """),
}
