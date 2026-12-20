import Foundation
import Darwin

@main struct PlaybackTest {
    static func main() {
        let io = AudioIO()
        let buffer = Data(repeating:0,count:14400)
        var finished = 0
        io.onFailure = { message in
            print("Audio failure: \(message)")
            exit(1)
        }
        io.play(buffer,rate:24000) { fatalError("cleared buffer reported as played") }
        io.clear()
        io.pause()
        io.play(buffer,rate:24000) {
            finished += 1
        }
        io.play(buffer,rate:24000) {
            precondition(finished == 1)
            print("Silent output queue, pause, resume and clear passed")
            io.stop()
            exit(0)
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+0.6) {
            precondition(finished == 0)
            io.resume()
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+5) { print("playback stalled"); exit(1) }
        RunLoop.main.run()
    }
}
