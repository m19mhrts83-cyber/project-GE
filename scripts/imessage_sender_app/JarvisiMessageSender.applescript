-- JarvisiMessageSender.app（bundle id com.matsunoma.jarvis.imessage-sender）
-- 2026-12-02: iMessage 送信係（scripts/jarvis_imessage_send_worker.py）から Messages を操作する部分だけを包むアプレット。
-- 係の Python は識別子のない ad-hoc 署名なので、TCC の「オートメーション」に名前付きで出ず許可を付けられなかった。
-- このアプリは LaunchServices（open）で起動するので、許可の一覧に「JarvisiMessageSender」として出る。
-- ビルド: launchd/build_imessage_sender_app.sh
--
-- 起動のしかた:
--   open -g -a JarvisiMessageSender            → on run: 送らずに Messages に1回話しかける（許可ダイアログを出す・確認）
--                                                 結果は ~/Library/Application Support/jarvis-imessage-sender/ping.result
--   open -g -a JarvisiMessageSender <依頼dir>   → on open: 依頼dir の handle / body / deadline を読んで1通送る
--                                                 結果は <依頼dir>/result（"ok" か "error <番号> <内容>"）
-- 安全: deadline（epoch 秒）を過ぎていたら送らない。許可ダイアログ待ちの間に係が諦めて依頼dirを消した時も送らない。

on run
	set outPath to (POSIX path of (path to home folder)) & "Library/Application Support/jarvis-imessage-sender/ping.result"
	try
		set n to my countAccounts()
		my writeText(outPath, "ok accounts=" & n)
	on error errMsg number errNum
		my writeText(outPath, "error " & errNum & " " & errMsg)
	end try
end run

on open theItems
	repeat with anItem in theItems
		my handleRequest(POSIX path of anItem)
	end repeat
end open

on handleRequest(d)
	if d does not end with "/" then set d to d & "/"
	set resPath to d & "result"
	try
		set h to my readText(d & "handle")
		set m to my readText(d & "body")
		set dl to (my readText(d & "deadline")) as number
		-- 初回はここで「Messages を制御する」許可のダイアログが出る（押されるまで待つ）
		my countAccounts()
		if ((do shell script "date +%s") as number) > dl then error "deadline passed (not sent)" number 9001
		try
			do shell script "test -f " & quoted form of (d & "handle")
		on error
			error "request withdrawn (not sent)" number 9002
		end try
		tell application "Messages"
			try
				set s to 1st account whose service type = iMessage
				set b to participant h of s
			on error
				set s to 1st service whose service type = iMessage
				set b to buddy h of s
			end try
			send m to b
		end tell
		my writeText(resPath, "ok")
	on error errMsg number errNum
		try
			my writeText(resPath, "error " & errNum & " " & errMsg)
		end try
	end try
end handleRequest

on countAccounts()
	tell application "Messages"
		try
			return count of accounts
		on error
			return count of services
		end try
	end tell
end countAccounts

on readText(p)
	return read (POSIX file p) as «class utf8»
end readText

on writeText(p, t)
	set f to open for access (POSIX file p) with write permission
	try
		set eof f to 0
		write t to f as «class utf8»
		close access f
	on error errMsg number errNum
		close access f
		error errMsg number errNum
	end try
end writeText
