// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

//! Shows a Windows notification when an agent is done or needs you. Pressing it brings the window back,
//! and tells the page which conversation it was about.

use tauri::AppHandle;

/// Short, and without anything that could hide or reorder the words.
fn plain(text: &str, most: usize) -> String {
    let text: String = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .filter(|c| !matches!(c, '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'))
        .collect();
    let short: String = text.trim().chars().take(most).collect();
    if text.trim().chars().count() > most {
        format!("{short}…")
    } else {
        short
    }
}

#[cfg(windows)]
pub fn show(app: AppHandle, title: &str, body: &str, about: String) -> Result<(), String> {
    windows_notice(app, &plain(title, 80), &plain(body, 140), about).map_err(|_| "Windows didn't show the notification.".into())
}

#[cfg(not(windows))]
pub fn show(_app: AppHandle, title: &str, body: &str, _about: String) -> Result<(), String> {
    _ = (plain(title, 80), plain(body, 140));
    Ok(())
}

#[cfg(windows)]
fn windows_notice(app: AppHandle, title: &str, body: &str, about: String) -> windows::core::Result<()> {
    use tauri::{Emitter, Manager};
    use windows::Data::Xml::Dom::XmlDocument;
    use windows::Foundation::TypedEventHandler;
    use windows::UI::Notifications::{ToastNotification, ToastNotificationManager, ToastTemplateType};
    use windows::Win32::System::Registry::{HKEY_CURRENT_USER, REG_SZ, RegSetKeyValueW};
    use windows::core::{HSTRING, h, w};

    let id = HSTRING::from(app.config().identifier.as_str());
    // Windows only shows these for programs it knows by name, and this one has no installer to tell it.
    static REGISTERED: std::sync::Once = std::sync::Once::new();
    let mut reg_err = None;
    REGISTERED.call_once(|| {
        let name: Vec<u16> = "ezhx\0".encode_utf16().collect();
        let key = HSTRING::from(format!("Software\\Classes\\AppUserModelId\\{id}"));
        if let Err(err) = unsafe {
            RegSetKeyValueW(
                HKEY_CURRENT_USER,
                &key,
                w!("DisplayName"),
                REG_SZ.0,
                Some(name.as_ptr().cast()),
                (name.len() * 2) as u32,
            )
        }
        .ok()
        {
            reg_err = Some(err);
        }
    });
    if let Some(err) = reg_err {
        return Err(err);
    }

    let page: XmlDocument = ToastNotificationManager::GetTemplateContent(ToastTemplateType::ToastText02)?;
    let lines = page.GetElementsByTagName(h!("text"))?;
    for (at, words) in [title, body].into_iter().enumerate() {
        lines.Item(at as u32)?.AppendChild(&page.CreateTextNode(&HSTRING::from(words))?)?;
    }
    let toast = ToastNotification::CreateToastNotification(&page)?;
    toast.Activated(&TypedEventHandler::new(move |_, _| {
        if let Some(window) = app.get_webview_window("main") {
            _ = window.unminimize();
            _ = window.set_focus();
        }
        _ = app.emit("notice", &about);
        Ok(())
    }))?;
    ToastNotificationManager::CreateToastNotifierWithId(&id)?.Show(&toast)
}

#[cfg(test)]
mod tests {
    use super::plain;

    #[test]
    fn words_are_short_and_plain() {
        assert_eq!(plain(" Add\nhello\t\u{202e}now ", 80), "Add hello now");
        assert_eq!(plain(&"é".repeat(90), 80), format!("{}…", "é".repeat(80)));
    }
}
