mod fileguard;
use serde::Serialize;
use std::{
    collections::HashSet,
    env, fs,
    io::{Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
pub const SCENARIOS: [(&str, &str); 4] = [
    ("plain", "project"),
    ("spaces", "project with spaces"),
    ("unicode", "проект 日本語 ñ"),
    (
        "nested",
        "nested folder/long_path_segment_long_path_segment_long_path_segment_/project",
    ),
];
const MAX_OUTPUT: u64 = 48_000;
const LOG_CAP: u64 = 16 * 1024 * 1024;
#[derive(Clone, Debug)]
pub struct Options {
    pub source: PathBuf,
    pub command: Vec<String>,
    pub trust: bool,
    pub scenarios: Vec<String>,
    pub excludes: Vec<String>,
    pub include_generated: bool,
    pub timeout: f64,
    pub max_copy_mib: u64,
    pub path: Option<String>,
    pub preserve: Vec<String>,
    pub offline: bool,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            source: ".".into(),
            command: vec![],
            trust: false,
            scenarios: vec![],
            excludes: vec![],
            include_generated: false,
            timeout: 120.,
            max_copy_mib: 2048,
            path: None,
            preserve: vec![],
            offline: false,
        }
    }
}
#[derive(Debug, Serialize, Clone)]
pub struct ResultRow {
    pub scenario: String,
    pub relative_path: String,
    pub status: String,
    pub exit_code: Option<i32>,
    pub elapsed_seconds: f64,
    pub copied_bytes: u64,
    pub error: Option<String>,
    pub output_tail: String,
    pub output_truncated: bool,
}
#[derive(Debug, Serialize)]
pub struct Report {
    pub version: &'static str,
    pub offline_enforced: bool,
    pub results: Vec<ResultRow>,
    pub all_passed: bool,
}
fn cancelled(c: &AtomicBool) -> bool {
    c.load(Ordering::Relaxed)
}
fn ioerr(_: std::io::Error) -> String {
    "Local filesystem operation failed".into()
}
fn copy(
    src: &Path,
    dst: &Path,
    ex: &HashSet<String>,
    limit: u64,
    c: &AtomicBool,
    bytes: &mut u64,
    entries: &mut usize,
    depth: usize,
) -> Result<(), String> {
    if depth > 64 {
        return Err("Source depth exceeds limit".into());
    }
    fileguard::ordinary_tree(src)?;
    fs::create_dir(dst).map_err(ioerr)?;
    for ent in fs::read_dir(src).map_err(ioerr)? {
        if cancelled(c) {
            return Err("Cancelled".into());
        }
        let e = ent.map_err(ioerr)?;
        *entries += 1;
        if *entries > 100_000 {
            return Err("Source entry limit exceeded".into());
        }
        if ex.contains(&e.file_name().to_string_lossy().to_string()) {
            continue;
        }
        let p = e.path();
        let to = dst.join(e.file_name());
        let m = fs::symlink_metadata(&p).map_err(ioerr)?;
        if fileguard::linked(&m) {
            return Err("Link/reparse point in source; exclude explicitly".into());
        }
        if m.is_dir() {
            copy(&p, &to, ex, limit, c, bytes, entries, depth + 1)?;
        } else if m.is_file() {
            let remaining = limit.checked_sub(*bytes).ok_or("Copy limit exceeded")?;
            let (mut f, opened) = fileguard::open_regular(&p, remaining, true)?;
            let mut out = fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&to)
                .map_err(ioerr)?;
            let mut read = 0u64;
            let mut buf = [0u8; 65536];
            loop {
                if cancelled(c) {
                    return Err("Cancelled".into());
                }
                let n = f.read(&mut buf).map_err(ioerr)?;
                if n == 0 {
                    break;
                }
                read += n as u64;
                if read > remaining {
                    return Err("Copy limit exceeded".into());
                }
                out.write_all(&buf[..n]).map_err(ioerr)?;
            }
            if !fileguard::unchanged(&p, &f, &opened, read) {
                return Err("File changed during copy".into());
            }
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                fs::set_permissions(
                    &to,
                    fs::Permissions::from_mode(0o600 | (opened.permissions().mode() & 0o100)),
                )
                .map_err(ioerr)?;
            }
            *bytes += read;
        } else {
            return Err("Special file in source; exclude explicitly".into());
        }
    }
    Ok(())
}
fn clean_env(home: &Path, o: &Options) -> Result<Vec<(String, String)>, String> {
    let mut m = std::collections::BTreeMap::new();
    for k in [
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "SYSTEMDRIVE",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
    ]
    .iter()
    .map(|x| x.to_string())
    .chain(o.preserve.iter().cloned())
    {
        if let Ok(v) = env::var(&k) {
            m.insert(k.to_ascii_uppercase(), v);
        }
    }
    m.insert(
        "PATH".into(),
        o.path
            .clone()
            .or_else(|| env::var("PATH").ok())
            .unwrap_or_default(),
    );
    for (k, sub) in [
        ("HOME", ""),
        ("USERPROFILE", ""),
        ("TMPDIR", "tmp"),
        ("TMP", "tmp"),
        ("TEMP", "tmp"),
        ("APPDATA", "AppData/Roaming"),
        ("LOCALAPPDATA", "AppData/Local"),
        ("XDG_CACHE_HOME", ".cache"),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_STATE_HOME", ".local/state"),
    ] {
        let p = home.join(sub);
        fs::create_dir_all(&p).map_err(ioerr)?;
        m.insert(k.into(), p.to_string_lossy().into_owned());
    }
    #[cfg(windows)]
    {
        let h = home.to_string_lossy();
        if let Some((a, b)) = h.split_once(':') {
            m.insert("HOMEDRIVE".into(), format!("{a}:"));
            m.insert("HOMEPATH".into(), b.into());
        }
    }
    #[cfg(not(windows))]
    {
        m.remove("HOMEDRIVE");
        m.remove("HOMEPATH");
    }
    for (k, v) in [
        ("CI", "true"),
        ("PYTHONDONTWRITEBYTECODE", "1"),
        ("PYTHONUTF8", "1"),
        ("PYTHONIOENCODING", "utf-8"),
    ] {
        m.insert(k.into(), v.into());
    }
    Ok(m.into_iter().collect())
}
fn kill(c: &mut Child) {
    #[cfg(unix)]
    unsafe {
        libc::kill(-(c.id() as i32), libc::SIGKILL);
    }
    #[cfg(windows)]
    {
        if let Some(root) = env::var_os("SystemRoot") {
            let _ = Command::new(PathBuf::from(root).join("System32/taskkill.exe"))
                .args(["/pid", &c.id().to_string(), "/T", "/F"])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
        }
    }
    let _ = c.kill();
    let _ = c.wait();
}
fn launch(
    cmd: &mut Command,
    log: &Path,
    timeout: f64,
    c: &AtomicBool,
) -> (String, Option<i32>, Option<String>, String, bool) {
    let result = (|| -> Result<(String, Option<i32>, Option<String>), String> {
        let out = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(log)
            .map_err(ioerr)?;
        cmd.stdin(Stdio::null())
            .stdout(out.try_clone().map_err(ioerr)?)
            .stderr(out);
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        if cancelled(c) {
            return Ok(("cancelled".into(), None, None));
        }
        let mut child = cmd.spawn().map_err(|_| "Unable to launch executable")?;
        let st = Instant::now();
        loop {
            if cancelled(c)
                || st.elapsed().as_secs_f64() >= timeout
                || fs::metadata(log).map(|m| m.len() > LOG_CAP).unwrap_or(true)
            {
                let reason = if cancelled(c) {
                    "cancelled"
                } else if st.elapsed().as_secs_f64() >= timeout {
                    "timeout"
                } else {
                    "output_limit"
                };
                kill(&mut child);
                return Ok((reason.into(), None, Some(reason.into())));
            }
            match child.try_wait() {
                Ok(Some(s)) => {
                    #[cfg(unix)]
                    unsafe {
                        libc::kill(-(child.id() as i32), libc::SIGKILL);
                    }
                    return Ok((
                        if s.success() { "pass" } else { "fail" }.into(),
                        s.code(),
                        None,
                    ));
                }
                Ok(None) => (),
                Err(_) => {
                    kill(&mut child);
                    return Err("Unable to wait for process".into());
                }
            }
            std::thread::sleep(Duration::from_millis(25));
        }
    })();
    let (status, code, error) = result.unwrap_or_else(|e| ("error".into(), None, Some(e)));
    let (tail, truncated) = (|| -> Option<(String, bool)> {
        let mut f = fs::File::open(log).ok()?;
        let size = f.metadata().ok()?.len();
        f.seek(SeekFrom::Start(size.saturating_sub(MAX_OUTPUT)))
            .ok()?;
        let mut b = vec![];
        f.take(MAX_OUTPUT).read_to_end(&mut b).ok()?;
        Some((String::from_utf8_lossy(&b).into_owned(), size > MAX_OUTPUT))
    })()
    .unwrap_or_default();
    (status, code, error, tail, truncated)
}
fn offline_prefix(base: &Path, c: &AtomicBool) -> Result<Vec<String>, String> {
    #[cfg(target_os = "linux")]
    {
        let original = fs::read_link("/proc/self/ns/net").map_err(ioerr)?;
        // Use a system executable path, never a project executable for the isolation probe.
        let exe = ["/usr/bin/unshare", "/bin/unshare"]
            .into_iter()
            .find(|p| Path::new(p).is_file())
            .ok_or("Offline requires Linux unshare")?;
        let args = vec![
            exe.into(),
            "--user".into(),
            "--map-root-user".into(),
            "--net".into(),
            "--".into(),
        ];
        let self_exe = env::current_exe().map_err(ioerr)?;
        let mut cmd = Command::new(exe);
        cmd.args(&args[1..])
            .arg(self_exe)
            .arg("--internal-network-probe")
            .env_clear();
        let (status, _, _, out, _) = launch(&mut cmd, &base.join("probe.log"), 5., c);
        if status != "pass"
            || !out.trim().starts_with("net:[")
            || out.trim() == original.to_string_lossy()
        {
            return Err("Offline namespace could not be verified; no build started".into());
        }
        return Ok(args);
    }
    #[allow(unreachable_code)]
    {
        let _ = (base, c);
        Err("Offline enforcement unsupported on this platform; no build started".into())
    }
}
pub fn save(path: &Path, r: &Report) -> Result<(), String> {
    fileguard::save_new(
        path,
        &serde_json::to_vec_pretty(r).map_err(|_| "JSON error")?,
    )
}
pub fn run(
    o: &Options,
    c: &AtomicBool,
    mut progress: impl FnMut(&ResultRow),
) -> Result<Report, String> {
    if !o.trust || o.command.is_empty() || o.command[0].trim().is_empty() {
        return Err("Explicit trust and a build command are required".into());
    }
    if !o.timeout.is_finite()
        || o.timeout <= 0.
        || o.timeout > 86400.
        || o.max_copy_mib == 0
        || o.max_copy_mib > 65536
    {
        return Err("Invalid timeout or copy limit".into());
    }
    if o.scenarios
        .iter()
        .any(|x| !SCENARIOS.iter().any(|s| s.0 == x))
    {
        return Err("Unknown scenario".into());
    }
    fileguard::ordinary_tree(&o.source)?;
    let source = std::path::absolute(&o.source).map_err(ioerr)?;
    let temp = env::temp_dir();
    let temp = if cfg!(windows) {
        std::path::absolute(temp).map_err(ioerr)?
    } else {
        temp.canonicalize().map_err(ioerr)?
    };
    fileguard::ordinary_tree(&temp)?;
    if temp
        .canonicalize()
        .map_err(ioerr)?
        .starts_with(source.canonicalize().map_err(ioerr)?)
    {
        return Err("Temporary root must be outside source".into());
    }
    let root = tempfile::Builder::new()
        .prefix("buildanywhere-")
        .tempdir_in(&temp)
        .map_err(ioerr)?;
    let prefix = if o.offline {
        offline_prefix(root.path(), c)?
    } else {
        vec![]
    };
    let mut ex: HashSet<String> = o.excludes.iter().cloned().collect();
    if !o.include_generated {
        ex.extend(
            [
                ".git",
                ".venv",
                "node_modules",
                "__pycache__",
                ".pytest_cache",
            ]
            .map(str::to_string),
        );
    }
    let mut results = vec![];
    for (scenario, rel) in SCENARIOS {
        if !o.scenarios.is_empty() && !o.scenarios.iter().any(|s| s == scenario) {
            continue;
        }
        let st = Instant::now();
        let mut r = ResultRow {
            scenario: scenario.into(),
            relative_path: rel.into(),
            status: "running".into(),
            exit_code: None,
            elapsed_seconds: 0.,
            copied_bytes: 0,
            error: None,
            output_tail: String::new(),
            output_truncated: false,
        };
        progress(&r);
        let result = (|| -> Result<(), String> {
            if cancelled(c) {
                return Err("Cancelled".into());
            }
            let work = tempfile::Builder::new()
                .prefix(scenario)
                .tempdir_in(root.path())
                .map_err(ioerr)?;
            let project = work.path().join(rel);
            fs::create_dir_all(project.parent().unwrap()).map_err(ioerr)?;
            copy(
                &source,
                &project,
                &ex,
                o.max_copy_mib * 1024 * 1024,
                c,
                &mut r.copied_bytes,
                &mut 0,
                0,
            )?;
            let env = clean_env(&work.path().join("isolated-home"), o)?;
            let mut argv = prefix.clone();
            argv.extend(o.command.clone());
            let mut cmd = Command::new(&argv[0]);
            cmd.args(&argv[1..])
                .current_dir(&project)
                .env_clear()
                .envs(env);
            (
                r.status,
                r.exit_code,
                r.error,
                r.output_tail,
                r.output_truncated,
            ) = launch(&mut cmd, &work.path().join("build.log"), o.timeout, c);
            work.close()
                .map_err(|_| "Unable to remove temporary copy")?;
            Ok(())
        })();
        if let Err(e) = result {
            r.status = if cancelled(c) {
                "cancelled"
            } else {
                "copy_error"
            }
            .into();
            r.error = Some(e);
        }
        r.elapsed_seconds = st.elapsed().as_secs_f64();
        progress(&r);
        results.push(r);
    }
    root.close()
        .map_err(|_| "Unable to remove temporary root")?;
    Ok(Report {
        version: "0.2.0",
        offline_enforced: o.offline,
        all_passed: results.iter().all(|r| r.status == "pass"),
        results,
    })
}
