import AppKit
let dest = URL(fileURLWithPath:CommandLine.arguments[1])
for n in [16,32,128,256,512] {
    for scale in [1,2] {
        let s = CGFloat(n*scale)
        let rep = NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:Int(s),pixelsHigh:Int(s),bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:rep)
        let box = NSBezierPath(roundedRect:NSRect(x:s*0.09,y:s*0.09,width:s*0.82,height:s*0.82),xRadius:s*0.2,yRadius:s*0.2)
        NSGradient(starting:NSColor(srgbRed:0.12,green:0.68,blue:0.58,alpha:1),ending:NSColor(srgbRed:0.015,green:0.26,blue:0.275,alpha:1))!.draw(in:box,angle:285)
        for (i,length) in [0.12,0.30,0.48,0.25,0.37,0.18,0.09].enumerated() {
            let x = s*(0.5+Double(i-3)*0.088)
            let line = NSBezierPath()
            line.lineCapStyle = .round
            line.lineWidth = 0.054*s
            line.move(to:NSPoint(x:x,y:s*(0.5-length/2)))
            line.line(to:NSPoint(x:x,y:s*(0.5+length/2)))
            NSColor.white.withAlphaComponent(i == 6 ? 0.7 : 0.96).setStroke()
            line.stroke()
        }
        NSGraphicsContext.restoreGraphicsState()
        try rep.representation(using:.png,properties:[:])!.write(to:dest.appendingPathComponent("icon_\(n)x\(n)\(scale==2 ? "@2x":"").png"))
    }
}
