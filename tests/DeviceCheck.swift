import AVFoundation
import Foundation
import Darwin

// Hardware test: never request a new permission or save, analyze, or transmit PCM.
@main struct DeviceCheck {
    static func main() throws {
        guard AVCaptureDevice.authorizationStatus(for:.audio) == .authorized else {
            print("Audio device check skipped, no existing authorization.")
            exit(77)
        }
        let io = AudioIO()
        var packets = 0
        io.onPCM = { data in
            precondition(data.count == 1024)
            packets += 1
        }
        io.onFailure = { message in print(message); exit(1) }
        try io.start()
        let processed = io.echoCancellation
        var output = false
        io.play(Data(repeating:0,count:4800),rate:24000) { output = true }
        DispatchQueue.main.asyncAfter(deadline:.now()+0.75) {
            io.stop()
            print("AEC=\(processed) frames=\(packets) output=\(output)")
            exit(packets>0 && output ? 0 : 1)
        }
        RunLoop.main.run()
    }
}
