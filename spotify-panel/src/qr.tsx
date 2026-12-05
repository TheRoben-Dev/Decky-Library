import qrcode from "qrcode-generator";
import { useMemo } from "react";

/** QR code as inline SVG; inline styles so it renders anywhere (modals included). */
export function Qr({ text, size = 168 }: { text: string; size?: number }) {
  const svg = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    return q.createSvgTag({ cellSize: 4, margin: 0, scalable: true });
  }, [text]);
  return <div style={{ background: "#ECEAE5", padding: 10, lineHeight: 0, width: size, height: size, boxSizing: "content-box" }}
    dangerouslySetInnerHTML={{ __html: svg.replace("<svg ", `<svg style="width:${size}px;height:${size}px;display:block" `) }} />;
}
