import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from app.data import samples
try:
 from reportlab.pdfgen import canvas
except ImportError: canvas=None

def fallback_pdf(lines):
 def escape(line): return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
 stream = "BT\n/F1 12 Tf\n50 760 Td\n" + "\n".join(f"({escape(line)}) Tj\n0 -18 Td" for line in lines) + "\nET\n"
 objects = [
  "<< /Type /Catalog /Pages 2 0 R >>",
  "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
  "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
  "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}endstream",
 ]
 pdf = bytearray(b"%PDF-1.4\n")
 offsets = [0]
 for number, obj in enumerate(objects, 1):
  offsets.append(len(pdf)); pdf.extend(f"{number} 0 obj\n{obj}\nendobj\n".encode("latin-1"))
 xref = len(pdf); pdf.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
 for offset in offsets[1:]: pdf.extend(f"{offset:010d} 00000 n \n".encode())
 pdf.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
 return bytes(pdf)

out=Path(__file__).parent/"invoices"; out.mkdir(exist_ok=True)
for s in samples()[:4]:
 p=out/f"{s['id']}.pdf"
 inv=s["invoice"]
 lines=["ResolveAI Demo Invoice", f"Vendor: {inv.vendor_name}", f"Invoice: {inv.invoice_number}   PO: {inv.po_reference}"]
 lines += [f"{line.description} | {line.qty:g} x INR {line.unit_price:,.2f} = INR {line.amount:,.2f}" for line in inv.lines]
 lines.append(f"Total: INR {inv.total:,.2f}")
 if canvas:
  c=canvas.Canvas(str(p)); c.setFont("Helvetica-Bold",18); c.drawString(50,780,"ResolveAI Demo Invoice"); c.setFont("Helvetica",10); y=750
  c.drawString(50,y,f"Vendor: {inv.vendor_name}"); y-=18; c.drawString(50,y,f"Invoice: {inv.invoice_number}   PO: {inv.po_reference}"); y-=30
  for line in inv.lines: c.drawString(50,y,f"{line.description} | {line.qty:g} x INR {line.unit_price:,.2f} = INR {line.amount:,.2f}"); y-=18
  c.drawString(50,y,f"Total: INR {inv.total:,.2f}"); c.save()
 else:
  p.write_bytes(fallback_pdf(lines))
 print(p)
