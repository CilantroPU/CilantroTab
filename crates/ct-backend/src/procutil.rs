//! 子进程工具：带超时的命令运行、按 Python 语义终止进程、
//! Python poll() 风格的退出码文本、Windows Job Object 绑定。

use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

/// Windows 下不给子进程配控制台黑框；其他平台无此概念（返回 0 占位）。
#[cfg(windows)]
pub const NO_WINDOW: u32 = 0x0800_0000; // CREATE_NO_WINDOW

/// 给 Command 加上「无窗」标志（Windows）/ 独立进程组（POSIX，按需）。
pub fn configure_spawn(cmd: &mut Command, new_session: bool) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let _ = new_session; // Windows 无进程组概念，仅 POSIX 用
        cmd.creation_flags(NO_WINDOW);
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        if new_session {
            cmd.process_group(0);
        }
    }
    #[cfg(not(any(windows, unix)))]
    {
        let _ = new_session;
    }
}

/// 运行命令并捕获输出（带超时）。返回 (returncode, stdout, stderr)；
/// 超时/启动失败返回 Err(中文说明)。
pub fn run_capture(
    program: &str,
    args: &[&str],
    timeout: Duration,
) -> Result<(i32, String, String), String> {
    let mut cmd = Command::new(program);
    cmd.args(args)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    configure_spawn(&mut cmd, false);
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) => {
                if Instant::now() > deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err("命令执行超时".to_string());
                }
                std::thread::sleep(Duration::from_millis(30));
            }
            Err(e) => return Err(e.to_string()),
        }
    }
    let out = child
        .wait_with_output()
        .map_err(|e| e.to_string())?;
    Ok((
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).to_string(),
        String::from_utf8_lossy(&out.stderr).to_string(),
    ))
}

/// Python Popen.poll() 的文本：未退出 → "None"；退出码 → 数字；
/// POSIX 被信号杀死 → 负信号数。
pub fn poll_text(child: &mut Child) -> String {
    match child.try_wait() {
        Ok(Some(status)) => match status.code() {
            Some(c) => c.to_string(),
            None => {
                #[cfg(unix)]
                {
                    use std::os::unix::process::ExitStatusExt;
                    if let Some(sig) = status.signal() {
                        return format!("-{}", sig);
                    }
                }
                "None".to_string()
            }
        },
        _ => "None".to_string(),
    }
}

/// 等子进程退出，最多 timeout；退出返回 true。
pub fn wait_timeout(child: &mut Child, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => return true,
            Ok(None) => {
                if Instant::now() > deadline {
                    return false;
                }
                std::thread::sleep(Duration::from_millis(40));
            }
            Err(_) => return true,
        }
    }
}

/// Python Popen.terminate() 的等价：POSIX 发 SIGTERM，Windows TerminateProcess。
pub fn terminate_child(child: &mut Child) {
    #[cfg(unix)]
    {
        unsafe {
            libc::kill(child.id() as i32, libc::SIGTERM);
        }
    }
    #[cfg(not(unix))]
    {
        let _ = child.kill();
    }
}

/// POSIX 进程组终止（launcher 停浏览器用）：先 SIGTERM 整组。
#[cfg(unix)]
pub fn kill_group(child: &mut Child, sig: i32) {
    unsafe {
        libc::killpg(child.id() as i32, sig);
    }
}

// ------------------------------------------------------------ Windows Job Object
/// 把子进程绑入全局 Job Object（KILL_ON_JOB_CLOSE）：主进程退出时
/// 系统连带杀掉全部子进程。非 Windows 为空操作（与现版 winjob.py 对齐）。
#[cfg(windows)]
pub fn winjob_assign(child: &Child) {
    use std::os::windows::io::AsRawHandle;
    job_assign_handle(child.as_raw_handle() as isize);
}

#[cfg(windows)]
fn job_assign_handle(handle: isize) -> bool {
    use std::sync::OnceLock;
    static JOB: OnceLock<isize> = OnceLock::new();
    let job = *JOB.get_or_init(|| unsafe { create_job() });
    if job == 0 {
        return false;
    }
    unsafe {
        AssignProcessToJobObject(
            job as *mut std::ffi::c_void,
            handle as *mut std::ffi::c_void,
        ) != 0
    }
}

#[cfg(windows)]
unsafe fn create_job() -> isize {
    let job = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
    if job.is_null() {
        return 0;
    }
    let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
    info.basic.limit_flags = 0x0000_2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    let ok = SetInformationJobObject(
        job,
        9, // JobObjectExtendedLimitInformation
        &info as *const _ as *const std::ffi::c_void,
        std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
    );
    if ok == 0 {
        return 0;
    }
    job as isize
}

#[cfg(windows)]
#[repr(C)]
struct JOBOBJECT_BASIC_LIMIT_INFORMATION {
    per_process_user_time_limit: i64,
    per_job_user_time_limit: i64,
    limit_flags: u32,
    minimum_working_set_size: usize,
    maximum_working_set_size: usize,
    active_process_limit: u32,
    affinity: usize,
    priority_class: u32,
    scheduling_class: u32,
}

#[cfg(windows)]
#[repr(C)]
struct IO_COUNTERS {
    read_operation_count: u64,
    write_operation_count: u64,
    other_operation_count: u64,
    read_transfer_count: u64,
    write_transfer_count: u64,
    other_transfer_count: u64,
}

#[cfg(windows)]
#[repr(C)]
struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION {
    basic: JOBOBJECT_BASIC_LIMIT_INFORMATION,
    io_info: IO_COUNTERS,
    process_memory_limit: usize,
    job_memory_limit: usize,
    peak_process_memory_used: usize,
    peak_job_memory_used: usize,
}

#[cfg(windows)]
extern "system" {
    fn CreateJobObjectW(attrs: *mut std::ffi::c_void, name: *const u16) -> *mut std::ffi::c_void;
    fn SetInformationJobObject(
        job: *mut std::ffi::c_void,
        class: u32,
        info: *const std::ffi::c_void,
        len: u32,
    ) -> i32;
    fn AssignProcessToJobObject(
        job: *mut std::ffi::c_void,
        process: *mut std::ffi::c_void,
    ) -> i32;
}

#[cfg(not(windows))]
pub fn winjob_assign(_child: &Child) {}
