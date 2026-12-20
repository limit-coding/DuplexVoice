import SwiftUI
import AppKit

private let ink = Color(red:0.07,green:0.18,blue:0.19)
private let pine = Color(red:0.035,green:0.39,blue:0.365)
private let mint = Color(red:0.88,green:0.955,blue:0.93)
private let muted = Color(red:0.33,green:0.42,blue:0.42)

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication) -> Bool { true }
    func applicationDidFinishLaunching(_ notification:Notification) {
        NSApp.activate(ignoringOtherApps:true)
    }
}
@main struct XiaoLan: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var chat = Session()

    var body: some Scene {
        Window("小澜",id:"voice") {
            Desk(chat:chat)
                .preferredColorScheme(.light)
                .onReceive(NotificationCenter.default.publisher(for:NSApplication.willTerminateNotification)) { _ in chat.close() }
        }
        .defaultSize(width:926,height:622)
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentMinSize)
    }
}

struct Wave: View {
    var level: Double
    var active: Bool
    var talking: Bool
    var body: some View {
        TimelineView(.animation(minimumInterval:1/30, paused:!active)) { t in
            let time = active ? t.date.timeIntervalSinceReferenceDate : 0
            Canvas { ctx, size in
                let w = size.width, h = size.height
                let strength = talking ? 0.55 : level
                for j in 0..<32 {
                    var path = Path()
                    let k = Double(j)/31
                    for i in 0...160 {
                        let x = Double(i)/160
                        let env = pow(sin(x * .pi),1.8)
                        let a = sin(x * 9.6 + k * 2.7 - time * 2.4)
                        let b = cos(x * 14.5 - k * 4.0 + time * 1.7)
                        let y = h/2 + env * ((a + b*0.45) * (25 + 21 * strength) + (k-0.5)*80)
                        let point = CGPoint(x:x*w,y:y)
                        if i == 0 { path.move(to:point) } else { path.addLine(to:point) }
                    }
                    let c = Color(red:0.025 + k*0.10,green:0.36+k*0.32,blue:0.37+k*0.20)
                    ctx.stroke(path, with:.color(c.opacity(0.34+0.37*sin(k * .pi))), lineWidth:1.15)
                }
            }
        }.frame(height:212).accessibilityHidden(true)
    }
}

struct Desk: View {
    @ObservedObject var chat: Session
    @State private var draft = ""
    @State private var settings = false
    @State private var key = ""
    @FocusState private var focus: Bool
    private func metric(_ title:String, _ value:String, _ detail:String) -> some View {
        VStack(spacing:6) {
            Text(title).font(.system(size:11)).foregroundStyle(muted)
            Text(value).font(.system(size:14,weight:.medium,design:.rounded)).monospacedDigit()
        }.frame(maxWidth:.infinity).help(detail)
    }

    private var controls:some View {
        VStack(spacing:0) {
            HStack(spacing:9) {
                Image(systemName:"waveform").font(.system(size:16,weight:.bold)).foregroundStyle(.white)
                    .frame(width:32,height:32).background(pine,in:RoundedRectangle(cornerRadius:10))
                Text("小澜").font(.system(size:21,weight:.semibold))
                Spacer()
                HStack(spacing:6) {
                    Circle().fill(chat.listening ? pine : muted.opacity(0.55)).frame(width:7,height:7)
                    Text(chat.listening ? (chat.echoCancellation ? "收音中 · 回声消除" : "收音中 · 耳机模式") : "麦克风已关闭")
                }.font(.system(size:12)).foregroundStyle(muted)
            }
            Spacer()
            Wave(level:chat.volume,active:chat.busy || chat.listening,talking:chat.state=="正在说话" || chat.state=="正在试听")
                .padding(.horizontal,-15)
            Text(chat.state).font(.system(size:26,weight:.semibold)).padding(.bottom,9)
            Text(!chat.ready ? "本地语音引擎" : (chat.listening ? (chat.echoCancellation ? "说话就能打断，试试「停一下」" : "回声消除不可用，请佩戴耳机") : (chat.cloud ? "语音或文字提问，DeepSeek 回答" : "只复述原话，接入 DeepSeek 后可提问")))
                .foregroundStyle(muted).font(.system(size:13))
            Spacer()
            HStack(spacing:10) {
                Picker("音色",selection:Binding(get:{ chat.speaker },set:{ chat.selectSpeaker($0) })) {
                    ForEach(Speaker.all) { item in
                        Text(item.label).tag(item.id)
                    }
                }.pickerStyle(.menu).labelsHidden().accessibilityLabel("音色").help("切换音色，从下一次回复生效")
                Button(action:chat.preview) {
                    Label("试听",systemImage:"speaker.wave.2.fill")
                        .font(.system(size:13,weight:.medium)).foregroundStyle(pine)
                }.buttonStyle(.plain).disabled(!chat.ready || chat.configuring || (chat.busy && chat.state != "正在试听"))
            }.padding(.horizontal,13).padding(.bottom,16)
            HStack(spacing:10) {
                Button(action:chat.toggle) {
                    Label(chat.listening ? "结束收音" : (chat.cloud ? "开始对话" : "开始试音"),systemImage:chat.listening ? "mic.slash.fill" : "mic.fill")
                        .font(.system(size:15,weight:.medium)).frame(maxWidth:.infinity).frame(height:46)
                        .foregroundStyle(.white).background(chat.listening ? ink : pine,in:Capsule())
                }.buttonStyle(.plain).disabled(!chat.ready || chat.configuring).opacity(chat.ready ? 1 : 0.5)
                Button(action:chat.stop) {
                    Image(systemName:"stop.fill").frame(width:46,height:46)
                        .background(.white.opacity(0.8),in:Circle())
                }.buttonStyle(.plain).help("打断回复 (Esc)").disabled(!chat.busy || !chat.ready || chat.configuring)
                    .keyboardShortcut(.escape,modifiers:[])
            }
            .padding(.horizontal,12)
            Divider().padding(.vertical,24)
            HStack(spacing:2) {
                metric("识别与判断",chat.asr,"本地 ASR 与 Jev 推理耗时，不含静音等待")
                metric("话轮结束",chat.jev,"Jev 估计说话人已说完的概率")
                metric("首段语音",chat.latency,"提交文本到首段音频生成的时间，含云端回复等待")
            }
        }
        .padding(.horizontal,30).padding(.top,41).padding(.bottom,28)
        .frame(width:350)
        .background(LinearGradient(colors:[Color(red:0.94,green:0.973,blue:0.958),mint,Color(red:0.945,green:0.97,blue:0.965)],startPoint:.topLeading,endPoint:.bottomTrailing))
    }
    private var history:some View {
        ScrollViewReader { reader in
            ScrollView {
                VStack(alignment:.leading,spacing:22) {
                    ForEach(chat.messages) { message in
                        HStack {
                            if message.user { Spacer(minLength:48) }
                            VStack(alignment:message.user ? .trailing : .leading,spacing:6) {
                                Text((message.user ? "你" : "小澜") + (message.cut ? "  ·  已打断" : ""))
                                    .font(.system(size:12,weight:.medium)).foregroundStyle(muted)
                                Text(message.text).textSelection(.enabled).lineSpacing(4).font(.system(size:15))
                                    .padding(.horizontal,15).padding(.vertical,11)
                                    .background(message.user ? mint : Color(white:0.958),in:RoundedRectangle(cornerRadius:15))
                            }
                            if !message.user { Spacer(minLength:48) }
                        }
                    }
                    Color.clear.frame(height:1).id("bottom")
                }.padding(24)
            }
            .onChange(of:chat.messages.last?.text) { _,_ in reader.scrollTo("bottom",anchor:.bottom) }
        }
    }
    private var empty: some View {
        VStack(spacing:15) {
            Spacer()
            Image(systemName:"quote.bubble").font(.system(size:30,weight:.light)).foregroundStyle(pine)
                .frame(width:64,height:64).background(mint,in:Circle())
            Text(chat.cloud ? "想聊点什么？" : "还没启用智能对话")
                .font(.system(size:20,weight:.semibold))
            Text(chat.cloud ? "你的声音留在本机，转写文字发送给 DeepSeek。" : "现在只会复述你说的话。\n接入 DeepSeek，就可以向小澜提问。")
                .foregroundStyle(muted).font(.system(size:13)).multilineTextAlignment(.center).lineSpacing(5)
            if !chat.cloud {
                Button { if chat.listening { chat.end() }; settings = true } label: {
                    Label("启用智能对话",systemImage:"sparkles")
                        .padding(.vertical,10).padding(.horizontal,20)
                        .foregroundStyle(.white).background(pine,in:Capsule())
                }.buttonStyle(.plain).disabled(!chat.ready || chat.configuring)
            }
            Spacer()
        }.frame(maxWidth:.infinity)
    }

    var body: some View {
        HStack(spacing:0) {
            controls
            VStack(spacing:0) {
                HStack(spacing:12) {
                    Text(chat.cloud ? "智能对话" : "本地复述").font(.system(size:18,weight:.semibold))
                    Spacer()
                    Button { if chat.listening { chat.end() }; settings = true } label: {
                        HStack(spacing:6) {
                            Image(systemName:chat.cloud ? "cloud.fill" : "key")
                            Text(chat.cloud ? "DeepSeek" : "接入 DeepSeek")
                        }.padding(.horizontal,11).padding(.vertical,7)
                            .background(mint,in:Capsule()).foregroundStyle(pine)
                    }.buttonStyle(.plain).disabled(!chat.ready || chat.configuring)
                    Button(action:chat.reset) { Image(systemName:"trash").frame(width:26,height:28) }
                        .buttonStyle(.plain).foregroundStyle(muted).disabled(chat.messages.isEmpty || chat.configuring).help("清空本次对话")
                }.padding(.horizontal,24).padding(.top,39).padding(.bottom,18)
                Divider()
                if chat.messages.isEmpty { empty } else { history }
                if !chat.caption.isEmpty {
                    Text(chat.caption).font(.system(size:14)).lineLimit(3).foregroundStyle(pine)
                        .frame(maxWidth:.infinity,alignment:.trailing).padding(.horizontal,28).padding(.bottom,12)
                }
                if !chat.error.isEmpty {
                    HStack {
                        Text(chat.error).font(.callout).foregroundStyle(.red).textSelection(.enabled)
                        Spacer()
                        Button { chat.error = "" } label:{Image(systemName:"xmark")}.buttonStyle(.plain)
                    }.padding(.horizontal,24).padding(.bottom,10)
                }
                HStack {
                    TextField(chat.cloud ? "输入消息…" : "输入一段文字试音…",text:$draft)
                        .focused($focus).onSubmit(submit).textFieldStyle(.plain).font(.system(size:15))
                    Button(action:submit) {
                        Image(systemName:"arrow.up.circle.fill").font(.system(size:29))
                            .foregroundStyle(canSend ? pine : muted.opacity(0.38))
                    }.buttonStyle(.plain).disabled(!canSend)
                }.padding(.leading,18).padding(.trailing,11).frame(height:54)
                    .background(Color(white:0.974),in:RoundedRectangle(cornerRadius:17))
                    .overlay(RoundedRectangle(cornerRadius:17).stroke(focus ? pine.opacity(0.48) : Color.black.opacity(0.10)))
                    .padding(.horizontal,22)
                HStack {
                    Text(chat.cloud ? "DeepSeek Flash · 仅发送文字" : "本地试音 · 只复述，不回答")
                    Spacer()
                    Text(chat.ready ? "Qwen ASR  ·  Jev  ·  Qwen TTS" : "MLX  ·  Apple Silicon")
                        .help("语音检测 " + chat.vad)
                }.font(.system(size:11)).foregroundStyle(muted).padding(.horizontal,26).padding(.vertical,16)
            }.background(Color.white)
        }.foregroundStyle(ink).frame(minWidth:820,minHeight:590)
            .ignoresSafeArea(.container,edges:.top)
            .sheet(isPresented:$settings,onDismiss:{key=""}) {
                VStack(alignment:.leading,spacing:16) {
                    Text("接入 DeepSeek").font(.title2.bold())
                    Text("启用后，确认的文字和对话上下文会发送给 DeepSeek。音频留在本机，切换模式会清空对话。")
                        .font(.callout).foregroundStyle(muted).lineSpacing(4).fixedSize(horizontal:false,vertical:true)
                    Button("使用终端中的 DEEPSEEK_API_KEY") {
                        chat.useTerminal(); settings = false
                    }
                    Text("下次启动时重新读取终端配置。选择「恢复本地试音」可关闭。应用不保存密钥。")
                        .font(.caption).foregroundStyle(muted).fixedSize(horizontal:false,vertical:true)
                    Divider()
                    SecureField("或手动输入密钥，仅本次运行有效",text:$key).textFieldStyle(.roundedBorder)
                    HStack {
                        if chat.cloud { Button("恢复本地试音") { chat.setKey(""); settings = false } }
                        Spacer()
                        Button("取消") { settings = false }.keyboardShortcut(.cancelAction)
                        Button("启用对话") { chat.setKey(trimKey); settings = false }
                            .keyboardShortcut(.defaultAction).disabled(trimKey.isEmpty || !trimKey.utf8.allSatisfy { (33...126).contains($0) })
                    }
                }.padding(26).frame(width:420).preferredColorScheme(.light)
            }
    }
    private var trimKey:String { key.trimmingCharacters(in:.whitespacesAndNewlines) }
    private var canSend:Bool { chat.ready && !chat.configuring && !draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty }
    private func submit() { if canSend { chat.submit(draft); draft = "" } }
}
