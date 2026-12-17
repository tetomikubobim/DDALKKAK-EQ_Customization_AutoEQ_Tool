/**
 * 딸깍EQ 로그 접수: 앱이 보낸 보고서를 내 지메일로 보냄. (올리는 방법: 같은 폴더의 올리는_방법.md)
 * 이 파일은 Google Apps Script 에서 돎. 앱에는 이 스크립트의 주소만 들어감.
 */
const TO = '여기에_받을_메일_주소';      // 예: name@example.com
const PER_DAY = 50;                       // 하루에 받을 최대 개수
const MAX_ZIP = 1000000;                  // zip 최대 크기 (앱과 같은 값)

function doGet() {
  return ContentService.createTextOutput('딸깍EQ 로그 접수: ' + (TO.indexOf('@') > 0 ? '준비됨' : 'TO 에 메일 주소를 넣어 주세요'));
}

function doPost(e) {
  try {
    const raw = e && e.postData && e.postData.contents || '';
    if (raw.length > MAX_ZIP * 1.4 + 20000) return answer({ ok: false, error: 'big' });
    let d;
    try { d = JSON.parse(raw); } catch (x) { return answer({ ok: false, error: 'bad' }); }
    if (!d || d.v !== 1 || typeof d.zip !== 'string') return answer({ ok: false, error: 'bad' });

    let bytes, names;
    try {
      bytes = Utilities.base64Decode(d.zip);
      if (bytes.length > MAX_ZIP) return answer({ ok: false, error: 'big' });
      names = Utilities.unzip(Utilities.newBlob(bytes, 'application/zip', 'r.zip')).map(function (b) { return b.getName(); });
    } catch (x) { return answer({ ok: false, error: 'bad' }); }
    // 앱이 만드는 글 파일만 받음 (실행 파일 같은 것은 거절)
    if (!names.length || names.length > 10 || !names.every(function (n) { return /^\d_[^\/\\]{1,40}\.txt$/.test(n); }))
      return answer({ ok: false, error: 'bad' });

    if (!take()) return answer({ ok: false, error: 'busy' });
    const now = new Date();
    const id = Utilities.formatDate(now, 'Asia/Seoul', 'MMdd') + '-' + Utilities.getUuid().slice(0, 6).toUpperCase();
    const contact = text(d.contact, 200);
    const mail = {
      to: TO,
      subject: '[딸깍EQ 로그] ' + id + ' · ' + line(d.app, 30) + ' · ' + (line(d.headline, 100) || '점검 문제 없음'),
      body: ['접수 번호: ' + id, '버전: ' + line(d.app, 30), '연락처: ' + (contact || '(없음)'), '',
             '■ 적어 준 내용', text(d.note, 2000) || '(없음)', '', '■ 점검', text(d.headline, 200) || '문제 없음'].join('\n'),
      attachments: [Utilities.newBlob(bytes, 'application/zip', 'ddalkkak_' + id + '.zip')],
      name: '딸깍EQ 로그'
    };
    if (/^[\w.+-]+@[\w-]+(\.[\w-]+)+$/.test(contact)) mail.replyTo = contact;   // 답장을 누르면 바로 그 사람에게
    MailApp.sendEmail(mail);
    return answer({ ok: true, id: id });
  } catch (x) {
    console.error(x);
    return answer({ ok: false, error: 'bad' });
  }
}

/** 오늘 받은 개수를 세고, 남았으면 true. */
function take() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    if (MailApp.getRemainingDailyQuota() < 1) return false;
    const p = PropertiesService.getScriptProperties();
    const day = Utilities.formatDate(new Date(), 'Asia/Seoul', 'yyyy-MM-dd');
    const n = p.getProperty('day') === day ? Number(p.getProperty('n')) || 0 : 0;
    if (n >= PER_DAY) return false;
    p.setProperties({ day: day, n: String(n + 1) });
    return true;
  } finally {
    lock.releaseLock();
  }
}

function text(v, max) { return String(v == null ? '' : v).slice(0, max).trim(); }
function line(v, max) { return text(v, max).replace(/\s+/g, ' '); }
function answer(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

/** 편집기에서 한 번 실행: 메일 권한을 허락하고 시험 메일을 받아 봄. */
function testMail() {
  MailApp.sendEmail({ to: TO, subject: '[딸깍EQ 로그] 시험', body: '이 메일이 보이면 준비가 된 거예요.', name: '딸깍EQ 로그' });
}
