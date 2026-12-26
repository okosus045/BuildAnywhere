use buildanywhere::*;
use clap::Parser;
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
};
#[cfg(feature = "gui")]
mod gui;
#[derive(Parser)]
#[command(version, about = "Trusted-build portability tests, NOT a sandbox")]
struct Args {
    #[arg(long, default_value = ".")]
    project: PathBuf,
    #[arg(long)]
    trust_project: bool,
    #[arg(long)]
    scenario: Vec<String>,
    #[arg(long)]
    exclude: Vec<String>,
    #[arg(long)]
    include_generated: bool,
    #[arg(long, default_value_t = 120.)]
    timeout: f64,
    #[arg(long, default_value_t = 2048)]
    max_copy_mib: u64,
    #[arg(long)]
    path: Option<String>,
    #[arg(long)]
    preserve: Vec<String>,
    #[arg(long)]
    offline: bool,
    #[arg(long)]
    json: Option<PathBuf>,
    #[arg(long)]
    gui: bool,
    #[arg(last = true)]
    command: Vec<String>,
}
fn main() -> std::process::ExitCode {
    #[cfg(target_os = "linux")]
    if std::env::args().nth(1).as_deref() == Some("--internal-network-probe") {
        if let Ok(p) = std::fs::read_link("/proc/self/ns/net") {
            println!("{}", p.display());
            return 0.into();
        } else {
            return 2.into();
        }
    }
    let a = Args::parse();
    if a.gui {
        #[cfg(feature = "gui")]
        {
            return if gui::start().is_ok() { 0 } else { 2 }.into();
        }
        #[cfg(not(feature = "gui"))]
        {
            eprintln!("Build with --features gui");
            return 2.into();
        }
    }
    let o = Options {
        source: a.project,
        command: a.command,
        trust: a.trust_project,
        scenarios: a.scenario,
        excludes: a.exclude,
        include_generated: a.include_generated,
        timeout: a.timeout,
        max_copy_mib: a.max_copy_mib,
        path: a.path,
        preserve: a.preserve,
        offline: a.offline,
    };
    let c = Arc::new(AtomicBool::new(false));
    let cc = c.clone();
    let _ = ctrlc::set_handler(move || cc.store(true, Ordering::Relaxed));
    match run(&o, &c, |r| {
        if r.status != "running" {
            println!(
                "[{}] {} ({:.2}s) {:?}",
                r.status, r.scenario, r.elapsed_seconds, r.exit_code
            )
        }
    }) {
        Ok(r) => {
            if let Some(p) = a.json {
                if let Err(e) = save(&p, &r) {
                    eprintln!("{e}");
                    return 2.into();
                }
            }
            if r.all_passed { 0 } else { 1 }.into()
        }
        Err(e) => {
            eprintln!("{e}");
            2.into()
        }
    }
}
