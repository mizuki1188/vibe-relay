//! Демон эстафеты: найти работающий, запустить свой, остановить вместе с окном.
//!
//! Пока открыт stdin нашего дочернего процесса, демон живёт. Закрытое окно или
//! падение приложения закрывают его, и демон сам останавливает агентов.

use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

/// Первый запуск на Windows долгий: программа распаковывается, её проверяет антивирус.
const START_TIMEOUT: Duration = Duration::from_secs(90);
const ANSWER_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Connection {
    pub url: String,
    pub token: String,
}

/// Содержимое ~/.vibe_relay/daemon.json.
#[derive(Debug, Clone, Deserialize)]
pub struct Session {
    pub port: u16,
    pub token: String,
    pub version: String,
}

impl Session {
    pub fn connection(&self) -> Connection {
        Connection {
            url: format!("http://127.0.0.1:{}", self.port),
            token: self.token.clone(),
        }
    }

    /// Запрос к демону без сторонних библиотек: нужен только код ответа.
    pub fn request(&self, method: &str, path: &str, body: &str) -> std::io::Result<u16> {
        let address = SocketAddr::from((Ipv4Addr::LOCALHOST, self.port));
        let mut stream = TcpStream::connect_timeout(&address, ANSWER_TIMEOUT)?;
        stream.set_read_timeout(Some(ANSWER_TIMEOUT))?;
        stream.set_write_timeout(Some(ANSWER_TIMEOUT))?;
        // One write: piece by piece the request would go out as a dozen small packets.
        let request = format!(
            "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nAuthorization: Bearer {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            self.port,
            self.token,
            body.len()
        );
        stream.write_all(request.as_bytes())?;
        let mut line = String::new();
        BufReader::new(stream.take(1024)).read_line(&mut line)?;
        line.split_whitespace()
            .nth(1)
            .and_then(|code| code.parse().ok())
            .ok_or_else(|| std::io::Error::other("the answer is not HTTP"))
    }

    pub fn is_alive(&self) -> bool {
        matches!(self.request("GET", "/api/version", ""), Ok(200))
    }
}

/// Та же папка, что у команды vibe.
pub fn data_dir() -> Option<PathBuf> {
    let home = std::env::var_os("VIBE_RELAY_HOME")
        .map(PathBuf::from)
        .or_else(std::env::home_dir)?;
    Some(home.join(".vibe_relay"))
}

pub fn read_session(folder: &Path) -> Option<Session> {
    serde_json::from_str(&fs::read_to_string(folder.join("daemon.json")).ok()?).ok()
}

/// Программа демона лежит рядом с приложением: туда её кладёт установщик.
pub fn executable() -> Result<PathBuf, String> {
    if cfg!(debug_assertions) {
        if let Some(path) = std::env::var_os("VIBE_RELAY_DAEMON") {
            return Ok(path.into());
        }
    }
    let name = if cfg!(windows) {
        "vibe-relayd.exe"
    } else {
        "vibe-relayd"
    };
    let folder = std::env::current_exe()
        .map_err(|error| format!("The app cannot find its own folder: {error}"))?;
    Ok(folder.with_file_name(name))
}

/// Последние строки журнала: что демон успел сказать перед падением.
fn tail(path: &Path) -> String {
    let text = fs::read(path)
        .map(|bytes| String::from_utf8_lossy(&bytes).into_owned())
        .unwrap_or_default();
    let lines: Vec<&str> = text
        .lines()
        .filter(|line| !line.trim().is_empty())
        .collect();
    lines[lines.len().saturating_sub(4)..].join("\n")
}

fn spawn(program: &Path, log: &Path, origins: &[&str]) -> Result<Child, String> {
    let errors = File::create(log)
        .map_err(|error| format!("{} cannot be written: {error}", log.display()))?;
    let mut command = Command::new(program);
    command
        .args(["daemon", "--any-port", "--exit-with-stdin"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(errors);
    for origin in origins {
        command.args(["--allow-origin", origin]);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW: у демона и его агентов есть консоль, но её не видно.
        command.creation_flags(0x0800_0000);
    }
    command.spawn().map_err(|error| {
        format!(
            "The relay service did not start: {error}. Expected it at {}.",
            program.display()
        )
    })
}

/// Запускает демона и ждёт, пока он скажет, что готов.
pub fn start(
    program: &Path,
    folder: &Path,
    origins: &[&str],
    timeout: Duration,
) -> Result<(Child, Session), String> {
    fs::create_dir_all(folder)
        .map_err(|error| format!("{} cannot be created: {error}", folder.display()))?;
    let log = folder.join("desktop-daemon.log");
    let mut child = spawn(program, &log, origins)?;
    let output = child
        .stdout
        .take()
        .ok_or("The relay service has no output.")?;
    let (send, receive) = mpsc::channel();
    std::thread::spawn(move || {
        // Дочитываем до конца: иначе демон однажды встанет на заполненной трубе.
        for line in BufReader::new(output).lines().map_while(Result::ok) {
            let _ = send.send(line);
        }
    });
    let deadline = Instant::now() + timeout;
    loop {
        match receive.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
            Ok(line) if line.contains("\"ready\"") => break,
            Ok(_) => continue,
            Err(mpsc::RecvTimeoutError::Timeout) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!(
                    "The relay service did not answer in {} seconds.\n{}",
                    timeout.as_secs(),
                    tail(&log)
                ));
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                let _ = child.wait();
                return Err(format!(
                    "The relay service stopped while starting.\n{}",
                    tail(&log)
                ));
            }
        }
    }
    let session =
        read_session(folder).ok_or("The relay service did not write its session file.")?;
    Ok((child, session))
}

/// Демон приложения. child есть, только если запустили его мы.
#[derive(Default)]
pub struct Daemon {
    child: Option<Child>,
    session: Option<Session>,
    /// Окно закрывается: интерфейс успеет заметить обрыв, но поднимать демона заново нельзя.
    closing: bool,
}

pub enum Stop {
    /// Демон не наш или уже остановлен: окно можно закрывать.
    Done,
    /// Агенты ещё работают.
    Busy,
}

impl Daemon {
    /// Подключение к работающему демону, при необходимости запускает новый.
    pub fn connect(&mut self, version: &str) -> Result<Connection, String> {
        if self.closing {
            return Err("The app is closing.".into());
        }
        let folder = data_dir().ok_or("The home folder is not known.")?;
        if let Some(found) = read_session(&folder).filter(Session::is_alive) {
            if found.version != version {
                return Err(format!(
                    "Another relay service is running, version {}, and this app needs {version}. Stop it where you started it, and the app connects by itself.",
                    found.version
                ));
            }
            self.session = Some(found.clone());
            return Ok(found.connection());
        }
        self.drop_child();
        let origins: &[&str] = if cfg!(debug_assertions) {
            &["http://127.0.0.1:1420"]
        } else {
            &[]
        };
        let (child, session) = start(&executable()?, &folder, origins, START_TIMEOUT)?;
        let connection = session.connection();
        self.child = Some(child);
        self.session = Some(session);
        Ok(connection)
    }

    fn drop_child(&mut self) {
        if let Some(mut child) = self.child.take() {
            drop(child.stdin.take());
            let _ = child.wait();
        }
    }

    /// Просит свой демон остановиться и ждёт, пока он уберёт агентов.
    pub fn stop(&mut self, force: bool) -> Stop {
        let (Some(child), Some(session)) = (self.child.as_mut(), self.session.as_ref()) else {
            return Stop::Done;
        };
        let body = if force { r#"{"force":true}"# } else { "{}" };
        if matches!(session.request("POST", "/api/shutdown", body), Ok(409)) {
            return Stop::Busy;
        }
        self.closing = true;
        drop(child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(25);
        while Instant::now() < deadline && matches!(child.try_wait(), Ok(None)) {
            std::thread::sleep(Duration::from_millis(50));
        }
        self.child = None;
        Stop::Done
    }
}

#[cfg(all(test, unix))]
mod tests {
    use std::os::unix::fs::PermissionsExt;

    use super::*;

    /// Скрипт вместо демона: настоящий проверяет smoke-тест собранного приложения.
    fn script(folder: &Path, text: &str) -> PathBuf {
        let path = folder.join("daemon.sh");
        fs::write(&path, format!("#!/bin/sh\n{text}\n")).expect("script");
        fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).expect("mode");
        path
    }

    const SESSION: &str =
        r#"{"port": 4321, "token": "t0k", "pid": 1, "version": "2.0.0", "started_at": 1.5}"#;

    #[test]
    fn starts_and_reads_the_session() {
        let temp = tempfile::tempdir().expect("temp");
        let folder = temp.path().join("data");
        let args = temp.path().join("args");
        let program = script(
            temp.path(),
            &format!(
                "echo \"$@\" > '{}'\necho '{SESSION}' > '{}'\necho noise\necho '{{\"event\": \"ready\"}}'\ncat > /dev/null",
                args.display(),
                folder.join("daemon.json").display()
            ),
        );
        let (mut child, session) =
            start(&program, &folder, &["http://x"], Duration::from_secs(10)).expect("start");
        assert_eq!(
            session.connection(),
            Connection {
                url: "http://127.0.0.1:4321".into(),
                token: "t0k".into()
            }
        );
        assert_eq!(
            fs::read_to_string(args).expect("args").trim(),
            "daemon --any-port --exit-with-stdin --allow-origin http://x"
        );
        drop(child.stdin.take());
        assert!(
            child.wait().expect("exit").success(),
            "закрытый stdin завершает демона"
        );
    }

    #[test]
    fn a_crash_is_explained_with_the_log() {
        let temp = tempfile::tempdir().expect("temp");
        let program = script(temp.path(), "echo 'config is damaged' >&2\nexit 1");
        let error =
            start(&program, temp.path(), &[], Duration::from_secs(10)).expect_err("must fail");
        assert!(
            error.contains("stopped while starting") && error.contains("config is damaged"),
            "{error}"
        );
    }

    #[test]
    fn silence_is_not_waited_for_forever() {
        let temp = tempfile::tempdir().expect("temp");
        let program = script(temp.path(), "exec sleep 30");
        let started = Instant::now();
        let error =
            start(&program, temp.path(), &[], Duration::from_millis(300)).expect_err("must fail");
        assert!(
            error.contains("did not answer") && started.elapsed() < Duration::from_secs(5),
            "{error}"
        );
    }

    #[test]
    fn a_missing_program_names_its_place() {
        let temp = tempfile::tempdir().expect("temp");
        let error = start(
            &temp.path().join("nowhere"),
            temp.path(),
            &[],
            Duration::from_secs(1),
        )
        .expect_err("must fail");
        assert!(error.contains("nowhere"), "{error}");
    }

    #[test]
    fn a_dead_or_damaged_session_is_not_alive() {
        let temp = tempfile::tempdir().expect("temp");
        assert!(read_session(temp.path()).is_none());
        fs::write(temp.path().join("daemon.json"), "{").expect("write");
        assert!(read_session(temp.path()).is_none());
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("port").port();
        drop(listener);
        assert!(!Session {
            port,
            token: "x".into(),
            version: "1".into()
        }
        .is_alive());
    }

    #[test]
    fn a_live_session_answers_with_its_code() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("port").port();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept");
            let mut buffer = [0; 1024];
            let size = stream.read(&mut buffer).expect("read");
            stream
                .write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\n\r\n")
                .expect("write");
            String::from_utf8_lossy(&buffer[..size]).into_owned()
        });
        let session = Session {
            port,
            token: "t0k".into(),
            version: "1".into(),
        };
        assert_eq!(
            session
                .request("POST", "/api/shutdown", "{}")
                .expect("answer"),
            409
        );
        let request = server.join().expect("server");
        assert!(
            request.starts_with("POST /api/shutdown HTTP/1.1\r\n")
                && request.contains("Bearer t0k"),
            "{request}"
        );
    }

    #[test]
    fn nothing_to_stop_is_fine() {
        assert!(matches!(Daemon::default().stop(false), Stop::Done));
    }

    #[test]
    fn a_closing_app_does_not_start_the_daemon_again() {
        let mut daemon = Daemon {
            closing: true,
            ..Daemon::default()
        };
        assert!(daemon
            .connect("2.0.0")
            .expect_err("must refuse")
            .contains("closing"));
    }
}
