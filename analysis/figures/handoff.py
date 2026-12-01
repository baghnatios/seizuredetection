from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

destination = Path(__file__).resolve().parents[2] / "build" / "prototype-handoff.pdf"
destination.parent.mkdir(parents=True, exist_ok=True)
pdf = canvas.Canvas(str(destination), pagesize=landscape(letter))
pdf.setTitle("BME 462 Prototype Handoff")
pdf.setAuthor("Big Little Dogs · BME 462L")
W,H = landscape(letter)
paper, ink, muted, accent, rule, blue = map(colors.HexColor, ["#F8F4ED","#231D19","#584F47","#83392C","#D4C6B7","#2E5F77"])

def text(value,x,y,size=12,font="Helvetica",color=ink):
    pdf.setFillColor(color)
    pdf.setFont(font,size)
    pdf.drawString(x,H-y-size*.8,value)

def para(value,x,y,width,size=11.5,color=ink):
    p = Paragraph(value, ParagraphStyle("copy",fontName="Helvetica",fontSize=size,leading=size*1.38,textColor=color))
    _, height=p.wrap(width,H)
    p.drawOn(pdf,x,H-y-height)
    return y+height

def line(x1,y1,x2,y2,color=rule,width=.8):
    pdf.setStrokeColor(color)
    pdf.setLineWidth(width)
    pdf.line(x1,H-y1,x2,H-y2)

def panel(x,y,width,height,fill=colors.white,stroke=rule):
    pdf.setFillColor(fill)
    pdf.setStrokeColor(stroke)
    pdf.roundRect(x,H-y-height,width,height,8,stroke=1,fill=1)

def page(number, section, title, subtitle):
    pdf.setFillColor(paper)
    pdf.rect(0,0,W,H,stroke=0,fill=1)
    text("BME 462L  /  BIG LITTLE DOGS  /  PROTOTYPE HANDOFF",36,29,10,"Helvetica-Bold",accent)
    text(title,36,52,32,"Times-Roman")
    para(subtitle,36,94,718,12,muted)
    line(36,123,756,123)
    line(36,561,756,561)
    text(section,36,574,10,"Helvetica",muted)
    text(f"{number} / 3",720,574,10,"Helvetica",muted)

def item(label, value, x, y, width):
    text(label,x,y,13,"Helvetica-Bold",accent)
    return para(value,x,y+21,width)

page(1,"01  /  First recording","Record and read the microSD card","Use these steps with the continuous multisensor recorder that produced the design-review CSVs.")
panel(36,143,351,389)
panel(405,143,351,389)
text("Record on the bench",54,164,19,"Times-Roman")
p=195
for a,b in [
 ("1  Prepare the kit","Power off. Use an empty or backed-up FAT32 card and insert it in the Feather's built-in slot. Keep electrodes disconnected for the first check."),
 ("2  Verify the sketch","Open Sensors_With_EEG_RP2040_SD.ino with SDLogger.h in the same folder. Select Adafruit Feather RP2040 Adalogger, Philhower core 6.3.2 and SparkFun MAX3010x 1.1.2. Verify, then upload."),
 ("3  Record and stop","Keep the board still at startup. Open Serial Monitor at 115200 baud and confirm RECORDING. After 10-20 s, send <b>s</b>, or hold BOOT briefly and release. Wait for <b>STOPPED</b> or steady red D13 before powering off and removing the card."),
]:
    p=item(a,b,54,p,313)+18
text("Open the recording",423,164,19,"Times-Roman")
p=195
for a,b in [
 ("1  Copy the pair","Use a card reader. Copy the matching EEG####.CSV and SEN####.CSV to the <b>data/</b> folder beside <b>sd_viewer.py</b>. Keep their matching suffixes."),
 ("2  Start the viewer","In Terminal, open the folder containing sd_viewer.py and run <b>python3 sd_viewer.py</b>. The browser opens the local viewer. Pick the session and a time range."),
 ("3  Check the result","Confirm both files have rows, the time axis aligns, EEG sample indices are consecutive, and acquisition/SD drop counters are zero. Check validity flags before interpreting any channel."),
]:
    p=item(a,b,423,p,313)+18
para("Example completed run: session 0007 logged 45 min 28 s in 22.82 MB, with zero missing EEG samples.",423,465,305,11,blue)
pdf.showPage()

page(2,"02  /  Wiring reference","Circuit and signal connections","Firmware-backed connection map for the Feather RP2040 Adalogger. Verify the installed wiring before power-up.")

def module(x,y,w,h,title,description):
    panel(x,y,w,h)
    text(title,x+12,y+13,13,"Helvetica-Bold",accent)
    para(description,x+12,y+33,w-24,10.7,muted)

def arrow(x1,x2,y,color=blue):
    line(x1,y,x2,y,color,1.4)
    line(x2-6,y-3,x2,y,color,1.3)
    line(x2-6,y+3,x2,y,color,1.3)

module(36,158,120,78,"Electrodes","Two inputs plus reference")
module(179,158,125,78,"BioAmp EXG Pill","Analog OUT")
module(327,158,130,78,"ADC divider","Installed values to measure")
module(485,145,271,105,"Feather RP2040 Adalogger","A0 / GPIO26 receives the divider tap.<br/>ADC input range: 0-3.3 V. EEG target: 250 Hz.")
for x1,x2 in [(156,179),(304,327),(457,485)]:
    arrow(x1,x2,197)
module(36,277,261,95,"Shared I2C bus","SDA GPIO2 and SCL GPIO3 connect to all three sensors. MPU6050 0x68, MAX30102 0x57, AHT20 0x38.")
module(309,277,216,95,"External alert LED","D5 / GPIO5 to 220-330 ohm series resistor, then LED anode. Cathode to GND.")
module(537,277,219,95,"Built-in microSD","SPI1 uses GPIO18, 19, 20 and CS GPIO23. D13 is the onboard SD status indicator.")
for source_x, target_x, route_y in [(520,166,259),(590,417,269),(647,647,273)]:
    line(source_x,250,source_x,route_y,blue,1.2)
    line(source_x,route_y,target_x,route_y,blue,1.2)
    line(target_x,route_y,target_x,277,blue,1.2)
panel(36,397,720,135,fill=colors.HexColor("#F2E8DD"))
text("Resolve on the assembled unit before a worn test",53,416,17,"Times-Roman")
para("With the unit off, identify the exact board and breakout revisions, divider values and ground returns. Trace the rectangular 9 V battery through its installed regulator or power path. Record supply rails, connector labels, and the electrode montage. Check the ADC range off-body. Use only the lab-approved isolation and power setup for a worn recording.",53,443,684,11.5)
para('<link href="https://learn.adafruit.com/adafruit-feather-rp2040-adalogger/pinouts" color="#2E5F77">Reference: Adafruit Feather RP2040 Adalogger pinouts</link> and the two included firmware READMEs.',53,504,684,10)
pdf.showPage()

page(3,"03  /  Transfer and service","Accept, maintain, and continue","Proposed owner: the continuation team. Have them run the checklist while a current team member observes.")
panel(36,143,351,392)
panel(405,143,351,392)
text("Acceptance checks",54,164,19,"Times-Roman")
p=195
for a,b in [
 ("Receive and inventory","Hand over the assembled cap, removable electronics, labeled leads, test card and reader. Transfer the ZIP. Add the final cap/CAD files, costed BOM and as-built power notes when reconciled."),
 ("Repeat the continuous run","With electrodes off-body, start, record, stop, reopen the pair and cross-check the sample indices and drop counters. Log the board ID, firmware, card, date, and any failure."),
 ("Test the separate EEG event build","Off-body, verify a known-positive input drives external D5 and produces EVT####_EEG.CSV, EVT####_SEN.CSV and EVT####.TXT with complete=1. Open all three in View_Event.html. Check motion blocking and card recovery."),
]:
    p=item(a,b,54,p,313)+16
text("Care and service",423,164,19,"Times-Roman")
p=195
for a,b in [
 ("Before each run","Check the enclosure, lead strain relief and connectors. Replace compromised leads or media and repeat the bench check. Remove electronics before cleaning the cap and use the lab's cleaning procedure."),
 ("If a recording fails","Check power, card format and serial status with electrodes disconnected. Save partial files for debugging. Use a known-good card and short off-body run after any repair."),
 ("Open items and partner review","Record the assembled unit's battery runtime and verify the physical EEG-to-LED-to-card path. Agree with local partners on who receives a saved event and what information they need to review it."),
]:
    p=item(a,b,423,p,313)+16
para("Evidence: continuous recording demonstrated. EEG event firmware compiled and passed host replay and simulated SD checks. Physical EEG-triggered saving remains open.",54,479,313,10.5,blue)
pdf.showPage()
pdf.save()
