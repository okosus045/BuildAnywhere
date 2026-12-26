use buildanywhere::*;
use std::{fs, path::PathBuf, process::Command, sync::atomic::AtomicBool};
fn temp() -> (tempfile::TempDir, PathBuf) {
    let t = tempfile::tempdir().unwrap();
    let p = if cfg!(windows) {
        t.path().into()
    } else {
        t.path().canonicalize().unwrap()
    };
    let s = p.join("source");
    fs::create_dir(&s).unwrap();
    fs::write(s.join("hello.txt"), "hi").unwrap();
    (t, s)
}
fn fixture() -> Vec<String> {
    vec![
        std::env::current_exe()
            .unwrap()
            .to_string_lossy()
            .into_owned(),
        "--exact".into(),
        "fixture_child".into(),
        "--nocapture".into(),
    ]
}
#[test]
fn fixture_child() {
    if let Ok(mode) = std::env::var("BA_CHILD") {
        assert_eq!(fs::read_to_string("hello.txt").unwrap(), "hi");
        assert!(std::env::var("BA_SECRET").is_err());
        assert!(PathBuf::from(std::env::var("HOME").unwrap()).is_dir());
        assert!(!PathBuf::from("node_modules").exists());
        match mode.as_str() {
            "fail-space" => assert!(!std::env::current_dir()
                .unwrap()
                .file_name()
                .unwrap()
                .to_string_lossy()
                .contains(' ')),
            "sleep" => std::thread::sleep(std::time::Duration::from_secs(5)),
            "log" => println!("{}", "a".repeat(60000)),
            _ => {}
        }
        fs::write("hello.txt", "changed").unwrap();
    }
}
fn cli(s: &PathBuf, mode: &str) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_buildanywhere"));
    cmd.env("BA_CHILD", mode)
        .env("BA_SECRET", "dummy")
        .args(["--trust-project", "--preserve", "BA_CHILD", "--project"])
        .arg(s);
    cmd
}
fn invoke(s: &PathBuf, mode: &str, opts: &[&str]) -> (std::process::Output, serde_json::Value) {
    let report = s.parent().unwrap().join("report.json");
    let out = cli(s, mode)
        .arg("--json")
        .arg(&report)
        .args(opts)
        .arg("--")
        .args(fixture())
        .output()
        .unwrap();
    assert!(report.exists(), "{:?}", out);
    let r = serde_json::from_slice(&fs::read(report).unwrap()).unwrap();
    (out, r)
}
#[test]
fn all_scenarios() {
    let (_t, s) = temp();
    fs::create_dir(s.join("node_modules")).unwrap();
    let (o, r) = invoke(&s, "normal", &[]);
    assert!(o.status.success(), "{:?}", o);
    assert_eq!(r["results"].as_array().unwrap().len(), 4);
    assert_eq!(fs::read_to_string(s.join("hello.txt")).unwrap(), "hi");
}
#[test]
fn spaces_failure() {
    let (_t, s) = temp();
    let (o, r) = invoke(
        &s,
        "fail-space",
        &["--scenario", "plain", "--scenario", "spaces"],
    );
    assert_eq!(o.status.code(), Some(1));
    assert_eq!(r["results"][0]["status"], "pass");
    assert_eq!(r["results"][1]["status"], "fail");
}
#[test]
fn timeout() {
    let (_t, s) = temp();
    let (o, r) = invoke(&s, "sleep", &["--scenario", "plain", "--timeout", "0.1"]);
    assert_eq!(o.status.code(), Some(1));
    assert_eq!(r["results"][0]["status"], "timeout");
}
#[test]
fn output_tail() {
    let (_t, s) = temp();
    let (o, r) = invoke(&s, "log", &["--scenario", "plain"]);
    assert!(o.status.success());
    assert_eq!(r["results"][0]["output_truncated"], true);
    assert!(r["results"][0]["output_tail"].as_str().unwrap().len() <= 48000);
}
#[test]
fn copy_limit() {
    let (_t, s) = temp();
    fs::write(s.join("big"), vec![0; 1024 * 1024 + 1]).unwrap();
    let (o, r) = invoke(
        &s,
        "normal",
        &["--scenario", "plain", "--max-copy-mib", "1"],
    );
    assert_eq!(o.status.code(), Some(1));
    assert_eq!(r["results"][0]["status"], "copy_error");
}
#[test]
fn no_trust() {
    let (_t, s) = temp();
    assert_eq!(
        Command::new(env!("CARGO_BIN_EXE_buildanywhere"))
            .arg("--project")
            .arg(s)
            .arg("--")
            .args(fixture())
            .status()
            .unwrap()
            .code(),
        Some(2)
    );
}
#[test]
fn cancelled() {
    let (_t, s) = temp();
    let o = Options {
        trust: true,
        command: fixture(),
        source: s,
        scenarios: vec!["plain".into()],
        ..Default::default()
    };
    let r = run(&o, &AtomicBool::new(true), |_| {}).unwrap();
    assert_eq!(r.results[0].status, "cancelled");
}
#[test]
fn missing_executable() {
    let (_t, s) = temp();
    let o = Options {
        trust: true,
        command: vec!["buildanywhere-not-a-program".into()],
        source: s,
        scenarios: vec!["plain".into()],
        ..Default::default()
    };
    let r = run(&o, &AtomicBool::new(false), |_| {}).unwrap();
    assert_eq!(r.results[0].status, "error");
}
#[test]
fn new_only_report() {
    let (_t, s) = temp();
    let r = s.parent().unwrap().join("report");
    fs::write(&r, "keep").unwrap();
    let o = cli(&s, "normal")
        .args(["--scenario", "plain", "--json"])
        .arg(&r)
        .arg("--")
        .args(fixture())
        .output()
        .unwrap();
    assert_eq!(o.status.code(), Some(2));
    assert_eq!(fs::read_to_string(r).unwrap(), "keep");
}
#[test]
fn hardlink_rejected() {
    let (_t, s) = temp();
    fs::hard_link(s.join("hello.txt"), s.join("other")).unwrap();
    let (_, r) = invoke(&s, "normal", &["--scenario", "plain"]);
    assert_eq!(r["results"][0]["status"], "copy_error");
}
#[cfg(unix)]
#[test]
fn symlink_refused() {
    let (_t, s) = temp();
    std::os::unix::fs::symlink(s.join("hello.txt"), s.join("link")).unwrap();
    let (_, r) = invoke(&s, "normal", &["--scenario", "plain"]);
    assert_eq!(r["results"][0]["status"], "copy_error");
}
#[test]
fn offline_enforced_or_refused() {
    let (_t, s) = temp();
    let out = cli(&s, "normal")
        .args(["--scenario", "plain", "--offline", "--"])
        .args(fixture())
        .output()
        .unwrap();
    // Linux may permit the actual namespace probe, or refuse before any command.
    if out.status.success() {
        assert!(String::from_utf8_lossy(&out.stdout).contains("[pass]"));
    } else {
        assert_eq!(out.status.code(), Some(2), "{:?}", out);
        assert!(!String::from_utf8_lossy(&out.stdout).contains("[pass]"));
    }
}
