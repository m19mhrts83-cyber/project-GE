/**
 * 神大家AIナビ（旧 神・大家さん倶楽部 Q&A）— 登録・承認・パスワード再設定メール通知
 *
 * 配置: Google Apps Script プロジェクトに本ファイルを貼り付け
 * プロジェクト名案: kamiooya-qa-registration-notify
 *
 * スクリプトのプロパティ（プロジェクト設定 → スクリプト プロパティ）:
 *   SHARED_SECRET  … 呼び出し元と共有する秘密（必須）
 *   ADMIN_TO       … 承認依頼の宛先（type=registration 時必須）。複数はカンマ区切り
 *   APP_URL        … アプリURL。type=approval では必須。registration / password_reset では任意
 *   SENDER_NAME    … 差出人の表示名（任意。既定「神・大家さん倶楽部 事務局」）
 *   REPLY_TO       … 返信先アドレス（任意。事務局アドレスを入れる。未設定なら返信先は送信元のまま）
 *   FROM_ADDRESS   … 送信元アドレス（任意。2026-12-23）。実行アカウントの Gmail に「他のアドレスから送信」で
 *                    登録済みのアドレスだけ使える（GmailApp.getAliases() にあるか確かめる）。未設定なら従来どおり
 *                    MailApp で、送信元は実行アカウント。設定したのに別名に無い時も送信は止めず MailApp で送る（ログに残す）。
 *   ※ 送信元アドレスそのものは、FROM_ADDRESS を使わない限り、このスクリプトを実行する Google アカウントになる。
 *     事務局アドレスから送るには、事務局アカウントでデプロイし直す（運用手順の運営移管チェックリスト）か、
 *     実行アカウントの別名に事務局アドレスを登録して FROM_ADDRESS に入れる。
 *     FROM_ADDRESS を使うと GmailApp の権限（Gmail の送信）を初回に承認し直す必要がある。
 *
 * POST JSON:
 *   { secret, email, type?, member_no?, registered_at?, note?, ... }
 *   type 省略 / "registration" … 管理者へ承認依頼（member_no 任意・あれば本文に記載）
 *   type "approval"           … 申請者（email）へ承認完了＋APP_URL
 *                                 subject・body_text を渡すとその文面で送る（2026-12-25。合言葉が合う時だけ）。
 *                                 body_text の {{APP_URL}} の行にアプリURLのリンクが入る。空行で段落を分ける。
 *                                 渡されない・形が合わない（{{APP_URL}} が無い等）時は、このファイルの既定の文面で送る。
 *   type "received"           … 申請者へ「登録を受け付けました」（2026-12-10 案A。照合できればすぐ、できなければ運営の承認後に承認メール）
 *   type "rejection"          … 申請者へ却下通知（固定文）
 *   type "password_reset"     … 申請者へ再設定URL（reset_url 必須、または APP_URL+token）
 *   type "master_transfer"    … 指名管理者へマスター移譲の承認依頼（approval_url 必須）
 *
 * デプロイ: デプロイ → 新しいデプロイ → 種類「ウェブアプリ」
 *   実行ユーザー: 自分 / アクセスできるユーザー: 全員
 * → ウェブアプリ URL を NOTIFY_WEBHOOK_URL に保存
 *
 * メールは plain + htmlBody の両方を送る（Gmail の狭い幅での不自然な折り返しを抑える）
 */

function doPost(e) {
  try {
    var props = PropertiesService.getScriptProperties();
    var sharedSecret = props.getProperty('SHARED_SECRET') || '';
    var adminTo = props.getProperty('ADMIN_TO') || '';
    var appUrl = props.getProperty('APP_URL') || '';

    var raw = {};
    if (e && e.postData && e.postData.contents) {
      raw = JSON.parse(e.postData.contents);
    }
    // 初回の設定（2026-12-23）。運営がコピーしてデプロイしただけの、まだ合言葉の無いスクリプトに、
    // こちら（松野側）から合言葉と設定を一度だけ入れる。運営は合言葉を見ない・打たない。
    // 合言葉が入った後は何度送っても変えない（ALREADY_CLAIMED）。
    if (String(raw.type || '') === 'claim') {
      return claim_(props, sharedSecret, raw);
    }

    if (!sharedSecret) {
      return json_(500, {
        ok: false,
        error: 'SCRIPT_PROPERTIES_MISSING',
        message: 'SHARED_SECRET をスクリプトプロパティに設定してください'
      });
    }

    var body = raw;

    var gotSecret = String(body.secret || '');
    if (gotSecret !== sharedSecret) {
      return json_(401, { ok: false, error: 'UNAUTHORIZED' });
    }

    var notifyType = String(body.type || 'registration').trim().toLowerCase();
    if (
      notifyType !== 'registration' &&
      notifyType !== 'approval' &&
      notifyType !== 'received' &&
      notifyType !== 'rejection' &&
      notifyType !== 'password_reset' &&
      notifyType !== 'master_transfer'
    ) {
      return json_(400, { ok: false, error: 'INVALID_TYPE' });
    }

    var email = String(body.email || body.registrant_email || '').trim();
    if (!email) {
      return json_(400, { ok: false, error: 'EMAIL_REQUIRED' });
    }

    if (notifyType === 'approval') {
      return sendApprovalToApplicant_(email, appUrl, body);
    }
    if (notifyType === 'received') {
      return sendReceivedToApplicant_(email);
    }
    if (notifyType === 'rejection') {
      return sendRejectionToApplicant_(email);
    }
    if (notifyType === 'password_reset') {
      return sendPasswordResetToApplicant_(email, appUrl, body);
    }
    if (notifyType === 'master_transfer') {
      return sendMasterTransferToNominee_(email, appUrl, body);
    }
    return sendRegistrationToAdmin_(email, adminTo, appUrl, body);
  } catch (err) {
    return json_(500, {
      ok: false,
      error: 'INTERNAL',
      message: String(err && err.message ? err.message : err)
    });
  }
}

function sendRegistrationToAdmin_(registrantEmail, adminTo, appUrl, body) {
  if (!adminTo) {
    return json_(500, {
      ok: false,
      error: 'SCRIPT_PROPERTIES_MISSING',
      message: 'ADMIN_TO をスクリプトプロパティに設定してください'
    });
  }

  var registeredAt = String(body.registered_at || '').trim();
  var note = String(body.note || '').trim();
  var memberNo = String(body.member_no || body.memberNo || '').trim();
  var subject = '【神大家AIナビ】新規登録の承認をお願いします';

  var parts = [];
  parts.push({
    lines: [
      '神大家AIナビに新規登録がありました。'
    ]
  });
  parts.push({ lines: ['登録メール: ' + registrantEmail] });
  if (memberNo) {
    parts.push({ lines: ['会員番号: ' + memberNo] });
  }
  if (registeredAt) {
    parts.push({ lines: ['受付時刻: ' + registeredAt] });
  }
  if (note) {
    parts.push({ lines: ['メモ: ' + note] });
  }
  parts.push({
    lines: [
      'アプリに管理者でログインし、',
      '「ユーザー承認」から承認してください。'
    ]
  });
  if (appUrl) {
    parts.push({ lines: ['アプリURL:'], linkUrl: appUrl, linkLabel: appUrl });
  }
  parts.push({ lines: ['（このメールは自動送信です）'] });

  sendMail_(adminTo, subject, parts);
  return json_(200, { ok: true, type: 'registration' });
}

// 案A（2026-12-09 第5回運営協議・12/7 松野さん）: 会員から見た流れは一本。
// 登録直後に必ずこのメール → 申込と照合できればすぐ、できなければ運営の承認後に「承認されました」メール。
function sendReceivedToApplicant_(applicantEmail) {
  var subject = '【神大家AIナビ】登録を受け付けました';
  var parts = [
    {
      lines: [
        '神大家AIナビへのご登録を受け付けました。'
      ]
    },
    {
      lines: [
        '承認が済みましたら「登録が承認されました」のメールをお送りします。',
        'そのメールが届いてから、登録したメールアドレスとパスワードでログインしてください。'
      ]
    },
    { lines: ['（このメールは自動送信です）'] }
  ];

  sendMail_(applicantEmail, subject, parts);
  return json_(200, { ok: true, type: 'received' });
}

function sendApprovalToApplicant_(applicantEmail, appUrl, body) {
  if (!appUrl) {
    return json_(500, {
      ok: false,
      error: 'SCRIPT_PROPERTIES_MISSING',
      message: 'APP_URL をスクリプトプロパティに設定してください（承認完了メールに必須）'
    });
  }

  // 文面を Raimo の API（notifyApproval）から渡せる（2026-12-25 運営の文面変更。以後はこちらの publish だけで変えられる）
  var custom = approvalTextFromBody_(body || {}, appUrl);
  if (custom) {
    sendMail_(applicantEmail, custom.subject, custom.parts);
    return json_(200, { ok: true, type: 'approval', text: 'custom' });
  }

  var subject = '【神大家AIナビ】登録が承認されました';
  var parts = [
    {
      lines: [
        '神大家AIナビへのご登録が承認されました。'
      ]
    },
    {
      lines: [
        '承認が完了しました。',
        '以下のURLからアクセス（ログイン）して確認してください。'
      ]
    },
    { lines: [], linkUrl: appUrl, linkLabel: appUrl },
    { lines: ['（このメールは自動送信です）'] }
  ];

  sendMail_(applicantEmail, subject, parts);
  return json_(200, { ok: true, type: 'approval', text: 'default' });
}

/**
 * 渡された承認メールの文面を、送れる形（件名と parts）にする。形が合わなければ null（既定の文面で送る）。
 * ・件名は1行・150文字まで。本文は3000文字まで。本文には {{APP_URL}} が要る（承認メールにURLが無いと困るため）。
 * ・本文の改行は、本物の改行でも「\n」の2文字でもよい（Raimo の YAML から渡すため）。
 */
var APP_URL_TOKEN_ = '{{APP_URL}}';
function approvalTextFromBody_(body, appUrl) {
  var subject = typeof body.subject === 'string' ? body.subject.trim() : '';
  var text = typeof body.body_text === 'string' ? body.body_text : '';
  if (!subject && !text) return null;
  text = text.replace(/\\r\\n|\\n/g, '\n').replace(/\r\n?/g, '\n').trim();
  if (!subject || subject.length > 150 || /[\r\n]/.test(subject) ||
      !text || text.length > 3000 || text.indexOf(APP_URL_TOKEN_) < 0) {
    console.warn('承認メールの文面が形に合わないため、既定の文面で送ります');
    return null;
  }
  var parts = [];
  var paragraphs = text.split(/\n[ \t\u3000]*\n+/);
  for (var i = 0; i < paragraphs.length; i++) {
    var lines = paragraphs[i].split('\n');
    var buf = [];
    for (var j = 0; j < lines.length; j++) {
      var line = lines[j].replace(/\s+$/, '');
      if (line.trim() === APP_URL_TOKEN_) {
        parts.push({ lines: buf, linkUrl: appUrl, linkLabel: appUrl });
        buf = [];
      } else {
        buf.push(line.split(APP_URL_TOKEN_).join(appUrl));
      }
    }
    if (buf.length) parts.push({ lines: buf });
  }
  return { subject: subject, parts: parts };
}

function sendRejectionToApplicant_(applicantEmail) {
  var subject = '【神大家AIナビ】登録申請が却下されました';
  // 狭い画面でも「ご登録申請は却下されました。」が途中で切れないよう、
  // こちらで自然な位置に改行を固定する。
  var parts = [
    {
      lines: [
        '神大家AIナビへのご登録申請は却下されました。'
      ]
    },
    {
      lines: [
        '神・大家さん倶楽部へ申請した',
        'メールアドレスで申請しているか、',
        '確認してください。'
      ]
    },
    { lines: ['（このメールは自動送信です）'] }
  ];

  sendMail_(applicantEmail, subject, parts);
  return json_(200, { ok: true, type: 'rejection' });
}

function sendPasswordResetToApplicant_(applicantEmail, appUrl, body) {
  var resetUrl = String(body.reset_url || '').trim();
  if (!resetUrl) {
    var token = String(body.token || '').trim();
    var base = String(appUrl || '').trim().replace(/\/+$/, '');
    if (base && token) {
      resetUrl = base + '/#reset-password?token=' + encodeURIComponent(token);
    }
  }
  if (!resetUrl) {
    return json_(400, {
      ok: false,
      error: 'RESET_URL_REQUIRED',
      message: 'reset_url（または APP_URL + token）が必要です'
    });
  }

  var expiresNote = String(body.expires_at || '').trim();
  var subject = '【神大家AIナビ】パスワード再設定のご案内';
  var parts = [
    {
      lines: [
        '神大家AIナビのパスワード再設定リクエストを受け付けました。'
      ]
    },
    {
      lines: ['以下のURLから、新しいパスワードを設定してください。']
    },
    { lines: [], linkUrl: resetUrl, linkLabel: resetUrl }
  ];
  if (expiresNote) {
    parts.push({
      lines: [
        '有効期限: ' + expiresNote + 'まで',
        '（期限を過ぎるとリンクは使えません）'
      ]
    });
  } else {
    parts.push({
      lines: [
        'リンクの有効期限は、',
        '発行日の1週間後・日本時間23:59までです。'
      ]
    });
  }
  parts.push({
    lines: [
      '心当たりがない場合は、このメールを無視してください。',
      'パスワードは変更されません。'
    ]
  });
  parts.push({ lines: ['（このメールは自動送信です）'] });

  sendMail_(applicantEmail, subject, parts);
  return json_(200, { ok: true, type: 'password_reset' });
}

function sendMasterTransferToNominee_(nomineeEmail, appUrl, body) {
  var approvalUrl = String(body.approval_url || '').trim();
  if (!approvalUrl) {
    var token = String(body.token || '').trim();
    var base = String(appUrl || '').trim().replace(/\/+$/, '');
    if (base && token) {
      approvalUrl = base + '/#master-transfer?token=' + encodeURIComponent(token);
    }
  }
  if (!approvalUrl) {
    return json_(400, {
      ok: false,
      error: 'APPROVAL_URL_REQUIRED',
      message: 'approval_url（または APP_URL + token）が必要です'
    });
  }

  var fromEmail = String(body.from_email || '').trim();
  var expiresNote = String(body.expires_at || '').trim();
  var subject = '【神大家AIナビ】マスター管理者承認をしてください';
  var parts = [
    {
      lines: [
        '神大家AIナビのマスター管理者権限の移譲が依頼されています。'
      ]
    }
  ];
  if (fromEmail) {
    parts.push({ lines: ['現マスター: ' + fromEmail] });
  }
  parts.push({
    lines: [
      'マスター管理者承認をしてください。',
      '以下のURLを開き、指名されたアカウントで',
      'ログインしたうえで承認してください。'
    ]
  });
  parts.push({ lines: [], linkUrl: approvalUrl, linkLabel: approvalUrl });
  if (expiresNote) {
    parts.push({
      lines: [
        '有効期限: ' + expiresNote + 'まで',
        '（期限を過ぎるとリンクは使えません）'
      ]
    });
  }
  parts.push({
    lines: [
      '心当たりがない場合は、このメールを無視してください。',
      '権限は変更されません。'
    ]
  });
  parts.push({ lines: ['（このメールは自動送信です）'] });

  sendMail_(nomineeEmail, subject, parts);
  return json_(200, { ok: true, type: 'master_transfer' });
}

/**
 * plain + HTML の両方で送信。
 * parts: [{ lines: string[], linkUrl?: string, linkLabel?: string }]
 * lines の区切りは <br> / 改行で固定（Gmail の自動折り返し位置を制御するため）
 */
function sendMail_(to, subject, parts) {
  var plainBlocks = [];
  var htmlBlocks = [];

  for (var i = 0; i < parts.length; i++) {
    var part = parts[i] || {};
    var lines = part.lines || [];
    if (!lines.length && part.text) {
      lines = [String(part.text)];
    }

    var plainText = lines.join('\n');
    var htmlText = '';
    for (var j = 0; j < lines.length; j++) {
      if (j > 0) htmlText += '<br>';
      htmlText += escapeHtml_(lines[j]);
    }

    if (part.linkUrl) {
      var href = String(part.linkUrl);
      var label = String(part.linkLabel || part.linkUrl);
      if (plainText) {
        plainBlocks.push(plainText + '\n' + href);
      } else {
        plainBlocks.push(href);
      }
      htmlBlocks.push(
        '<p style="margin:0 0 16px 0;line-height:1.75;">' +
          (htmlText ? htmlText + '<br>' : '') +
          '<a href="' +
          escapeHtml_(href) +
          '" style="word-break:break-all;">' +
          escapeHtml_(label) +
          '</a></p>'
      );
    } else {
      plainBlocks.push(plainText);
      htmlBlocks.push(
        '<p style="margin:0 0 16px 0;line-height:1.75;">' + htmlText + '</p>'
      );
    }
  }

  var htmlBody =
    '<div style="font-family:sans-serif;font-size:15px;color:#222;line-height:1.75;">' +
    htmlBlocks.join('') +
    '</div>';

  var mail = {
    to: to,
    subject: subject,
    body: plainBlocks.join('\n\n'),
    htmlBody: htmlBody
  };
  var sender = senderOptions_();
  if (sender.name) mail.name = sender.name;
  if (sender.replyTo) mail.replyTo = sender.replyTo;
  if (sender.from && fromAliasAvailable_(sender.from)) {
    // 事務局アドレスから送る（2026-12-23）。GmailApp だけが from を指定できる（MailApp は実行アカウント固定）
    var opts = { htmlBody: mail.htmlBody, from: sender.from };
    if (mail.name) opts.name = mail.name;
    if (mail.replyTo) opts.replyTo = mail.replyTo;
    GmailApp.sendEmail(to, subject, mail.body, opts);
    return;
  }
  MailApp.sendEmail(mail);
}

/** FROM_ADDRESS が実行アカウントの「他のアドレスから送信」に登録済みか。無ければ従来の送信元で送る（止めない）。 */
function fromAliasAvailable_(from) {
  var want = String(from || '').trim().toLowerCase();
  if (!want) return false;
  var aliases = GmailApp.getAliases() || [];
  for (var i = 0; i < aliases.length; i++) {
    if (String(aliases[i]).trim().toLowerCase() === want) return true;
  }
  // 実行アカウント自身のアドレスなら from 指定は要らない（MailApp と同じ送信元）
  console.warn('FROM_ADDRESS が別名に登録されていないため、実行アカウントから送ります');
  return false;
}

/** 差出人名・返信先（2026-11-20 運営依頼: 神大家事務局から届いて見えるように） */
var DEFAULT_SENDER_NAME_ = '神・大家さん倶楽部 事務局';
var DEFAULT_REPLY_TO_ = ''; // 事務局アドレスはスクリプトプロパティ REPLY_TO に入れる（公開リポにアドレスを書かない）

function senderOptions_() {
  var props = PropertiesService.getScriptProperties();
  var name = String(props.getProperty('SENDER_NAME') || DEFAULT_SENDER_NAME_).trim();
  var replyTo = String(props.getProperty('REPLY_TO') || DEFAULT_REPLY_TO_).trim();
  var from = String(props.getProperty('FROM_ADDRESS') || '').trim();
  return { name: name, replyTo: replyTo, from: from };
}

function escapeHtml_(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** 初回の設定。合言葉が空の時だけ受け付ける。設定できる項目は決まった名前だけ。 */
var CLAIM_SETTINGS_ = ['ADMIN_TO', 'APP_URL', 'SENDER_NAME', 'REPLY_TO', 'FROM_ADDRESS'];
function claim_(props, sharedSecret, body) {
  if (sharedSecret) {
    return json_(409, { ok: false, error: 'ALREADY_CLAIMED' });
  }
  var secret = String(body.new_secret || '');
  if (secret.length < 32 || secret.length > 200) {
    return json_(400, { ok: false, error: 'INVALID_SECRET' });
  }
  var values = { SHARED_SECRET: secret };
  var settings = body.settings || {};
  for (var i = 0; i < CLAIM_SETTINGS_.length; i++) {
    var k = CLAIM_SETTINGS_[i];
    if (settings[k] !== undefined && settings[k] !== null) {
      values[k] = String(settings[k]).trim().slice(0, 500);
    }
  }
  props.setProperties(values);
  return json_(200, { ok: true, type: 'claim', set: Object.keys(values).sort() });
}

/** ブラウザで開いたときの簡易ヘルスチェック */
function doGet() {
  return json_(200, {
    ok: true,
    service: 'kamiooya-qa-registration-notify',
    hint: 'POST JSON { secret, email, type?: registration|approval|received|rejection|password_reset|master_transfer }',
    // 合言葉が入っているか（値は出さない）。初回の設定（claim）が済んだかを外から確かめる
    claimed: !!PropertiesService.getScriptProperties().getProperty('SHARED_SECRET'),
    // 承認メールの文面を受け取れる版か（2026-12-25）。貼り替えが済んだかを外から確かめる
    approval_text: 'post'
  });
}

function json_(status, obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(
    ContentService.MimeType.JSON
  );
}
