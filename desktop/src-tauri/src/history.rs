// 草稿箱 / 成片历史：SQLite 持久化层。
// 约定：本模块只负责存取，不含任何网络、发布、 Cookie 或密钥逻辑。

use std::fs;

use chrono::Local;
use rusqlite::{params, Connection, Row};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Project {
    pub id: i64,
    pub created_at: String,
    pub updated_at: String,
    pub mode: String,          // graphic|avatar|pip
    pub topic: String,
    pub title: String,
    pub cover_title: String,
    pub caption: String,
    pub hashtags: String,
    pub scenes_json: String,   // JSON 字符串
    pub video_type: String,
    pub duration_key: String,
    pub voice_key: String,
    pub voice_id: String,
    pub music_style: String,
    pub aspect: String,
    pub avatar_path: String,
    pub images_json: String,
    pub status: String,        // draft|done|failed
    pub video_path: String,
    pub cover_path: String,
    pub caption_path: String,
    pub charged_seconds: f64,
    pub duration_sec: f64,
    pub qc_ok: Option<bool>,
    pub qc_report: String,
    #[serde(default)]
    pub error: String,         // 失败原因（失败记录可回看，不再只显示一个 failed）
}

const CREATE_SCHEMA: &str = r#"
CREATE TABLE IF NOT EXISTS projects (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    mode            TEXT NOT NULL,
    topic           TEXT NOT NULL,
    title           TEXT NOT NULL,
    cover_title     TEXT NOT NULL,
    caption         TEXT NOT NULL,
    hashtags        TEXT NOT NULL,
    scenes_json     TEXT NOT NULL,
    video_type      TEXT NOT NULL,
    duration_key    TEXT NOT NULL,
    voice_key       TEXT NOT NULL,
    voice_id        TEXT NOT NULL,
    music_style     TEXT NOT NULL,
    aspect          TEXT NOT NULL,
    avatar_path     TEXT NOT NULL,
    images_json     TEXT NOT NULL,
    status          TEXT NOT NULL,
    video_path      TEXT NOT NULL,
    cover_path      TEXT NOT NULL,
    caption_path    TEXT NOT NULL,
    charged_seconds REAL NOT NULL,
    duration_sec    REAL NOT NULL,
    qc_ok           INTEGER,
    qc_report       TEXT NOT NULL,
    error           TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_projects_updated_at ON projects(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status);
CREATE INDEX IF NOT EXISTS idx_projects_mode ON projects(mode);
"#;

// 与 Project 字段顺序严格一致，供 SELECT 复用，避免两处列名漂移。
const SELECT_COLUMNS: &str =
    "id, created_at, updated_at, mode, topic, title, cover_title, caption, hashtags, \
     scenes_json, video_type, duration_key, voice_key, voice_id, music_style, aspect, \
     avatar_path, images_json, status, video_path, cover_path, caption_path, \
     charged_seconds, duration_sec, qc_ok, qc_report, error";

fn row_to_project(row: &Row<'_>) -> rusqlite::Result<Project> {
    Ok(Project {
        id: row.get(0)?,
        created_at: row.get(1)?,
        updated_at: row.get(2)?,
        mode: row.get(3)?,
        topic: row.get(4)?,
        title: row.get(5)?,
        cover_title: row.get(6)?,
        caption: row.get(7)?,
        hashtags: row.get(8)?,
        scenes_json: row.get(9)?,
        video_type: row.get(10)?,
        duration_key: row.get(11)?,
        voice_key: row.get(12)?,
        voice_id: row.get(13)?,
        music_style: row.get(14)?,
        aspect: row.get(15)?,
        avatar_path: row.get(16)?,
        images_json: row.get(17)?,
        status: row.get(18)?,
        video_path: row.get(19)?,
        cover_path: row.get(20)?,
        caption_path: row.get(21)?,
        charged_seconds: row.get(22)?,
        duration_sec: row.get(23)?,
        qc_ok: row.get::<_, Option<i32>>(24)?.map(|v| v != 0),
        qc_report: row.get(25)?,
        error: row.get(26)?,
    })
}

pub fn open_db(path: &std::path::Path) -> Result<Connection, String> {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)
                .map_err(|e| format!("创建数据库目录失败: {}", e))?;
        }
    }
    let conn = Connection::open(path).map_err(|e| format!("打开数据库失败: {}", e))?;
    conn.execute_batch(CREATE_SCHEMA)
        .map_err(|e| format!("初始化项目表失败: {}", e))?;
    // 迁移：老库没有 error 列 → 补上（保留既有历史数据）
    let has_error: bool = {
        let mut stmt = conn
            .prepare("PRAGMA table_info(projects)")
            .map_err(|e| format!("读取表结构失败: {}", e))?;
        let names: Vec<String> = stmt
            .query_map([], |r| r.get::<_, String>(1))
            .map_err(|e| format!("读取表结构失败: {}", e))?
            .filter_map(|x| x.ok())
            .collect();
        names.iter().any(|n| n == "error")
    };
    if !has_error {
        conn.execute(
            "ALTER TABLE projects ADD COLUMN error TEXT NOT NULL DEFAULT ''",
            [],
        )
        .map_err(|e| format!("迁移 error 列失败: {}", e))?;
    }
    Ok(conn)
}

pub fn save_project(conn: &Connection, p: &Project) -> Result<i64, String> {
    let now = Local::now().to_rfc3339();
    let qc_ok: Option<i32> = p.qc_ok.map(|b| if b { 1 } else { 0 });

    if p.id > 0 {
        // UPDATE 不覆盖 created_at：创建时间一经落库即视为不可变。
        let affected = conn
            .execute(
                "UPDATE projects SET
                     updated_at=?1, mode=?2, topic=?3, title=?4, cover_title=?5,
                     caption=?6, hashtags=?7, scenes_json=?8, video_type=?9,
                     duration_key=?10, voice_key=?11, voice_id=?12, music_style=?13,
                     aspect=?14, avatar_path=?15, images_json=?16, status=?17,
                     video_path=?18, cover_path=?19, caption_path=?20,
                     charged_seconds=?21, duration_sec=?22, qc_ok=?23, qc_report=?24,
                     error=?25
                 WHERE id=?26",
                params![
                    now,
                    p.mode,
                    p.topic,
                    p.title,
                    p.cover_title,
                    p.caption,
                    p.hashtags,
                    p.scenes_json,
                    p.video_type,
                    p.duration_key,
                    p.voice_key,
                    p.voice_id,
                    p.music_style,
                    p.aspect,
                    p.avatar_path,
                    p.images_json,
                    p.status,
                    p.video_path,
                    p.cover_path,
                    p.caption_path,
                    p.charged_seconds,
                    p.duration_sec,
                    qc_ok,
                    p.qc_report,
                    p.error,
                    p.id,
                ],
            )
            .map_err(|e| format!("更新项目失败: {}", e))?;
        if affected > 0 {
            return Ok(p.id);
        }
        // 影响 0 行 = 该记录已被删除。此前无条件返回 Ok(id)，导致前端后续每次保存
        // 都是空操作、历史永久静默失效。这里退化为新增，保证写入不丢。
    }

    {
        let created = if p.created_at.is_empty() {
            now.clone()
        } else {
            p.created_at.clone()
        };
        conn.execute(
            "INSERT INTO projects (
                 created_at, updated_at, mode, topic, title, cover_title, caption,
                 hashtags, scenes_json, video_type, duration_key, voice_key, voice_id,
                 music_style, aspect, avatar_path, images_json, status, video_path,
                 cover_path, caption_path, charged_seconds, duration_sec, qc_ok, qc_report,
                 error
             ) VALUES (
                 ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13,
                 ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22, ?23, ?24, ?25, ?26
             )",
            params![
                created,
                now,
                p.mode,
                p.topic,
                p.title,
                p.cover_title,
                p.caption,
                p.hashtags,
                p.scenes_json,
                p.video_type,
                p.duration_key,
                p.voice_key,
                p.voice_id,
                p.music_style,
                p.aspect,
                p.avatar_path,
                p.images_json,
                p.status,
                p.video_path,
                p.cover_path,
                p.caption_path,
                p.charged_seconds,
                p.duration_sec,
                qc_ok,
                p.qc_report,
                p.error,
            ],
        )
        .map_err(|e| format!("新增项目失败: {}", e))?;
        Ok(conn.last_insert_rowid())
    }
}

pub fn list_projects(conn: &Connection, limit: i64) -> Result<Vec<Project>, String> {
    // 只拼接常量列名，用户值一律走 ?1 绑定。
    let sql = format!(
        "SELECT {} FROM projects ORDER BY updated_at DESC LIMIT ?1",
        SELECT_COLUMNS
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|e| format!("准备查询失败: {}", e))?;
    let rows = stmt
        .query_map(params![limit], row_to_project)
        .map_err(|e| format!("查询项目失败: {}", e))?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row.map_err(|e| format!("读取项目失败: {}", e))?);
    }
    Ok(out)
}

pub fn delete_project(conn: &Connection, id: i64) -> Result<(), String> {
    conn.execute("DELETE FROM projects WHERE id = ?1", params![id])
        .map_err(|e| format!("删除项目失败: {}", e))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::{Path, PathBuf};

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(tag: &str) -> Self {
            let p = std::env::temp_dir().join(format!(
                "weike_history_{}_{}_{}",
                tag,
                std::process::id(),
                uuid::Uuid::new_v4()
            ));
            fs::create_dir_all(&p).unwrap();
            Self(p)
        }

        fn db_path(&self) -> PathBuf {
            self.0.join("history.sqlite")
        }

        fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn sample(id: i64, topic: &str) -> Project {
        Project {
            id,
            created_at: "2026-01-01T00:00:00+00:00".to_string(),
            updated_at: "2026-01-01T00:00:00+00:00".to_string(),
            mode: "graphic".to_string(),
            topic: topic.to_string(),
            title: format!("标题-{}", topic),
            cover_title: "封面标题".to_string(),
            caption: "这是一段文案".to_string(),
            hashtags: "#测试#短剧".to_string(),
            scenes_json: r#"[{"id":1,"text":"开场"}]"#.to_string(),
            video_type: "short".to_string(),
            duration_key: "30s".to_string(),
            voice_key: "female-warm".to_string(),
            voice_id: "voice-001".to_string(),
            music_style: "light".to_string(),
            aspect: "9:16".to_string(),
            avatar_path: String::new(),
            images_json: "[]".to_string(),
            status: "draft".to_string(),
            video_path: String::new(),
            cover_path: String::new(),
            caption_path: String::new(),
            charged_seconds: 12.5,
            duration_sec: 30.0,
            qc_ok: Some(true),
            qc_report: "{}".to_string(),
            error: String::new(),
        }
    }

    #[test]
    fn test_open_db_creates_schema_and_indexes() {
        let tmp = TempDir::new("schema");
        let conn = open_db(&tmp.db_path()).unwrap();
        let tables: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='projects'",
                params![],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(tables, 1);
        let indexes: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND tbl_name='projects'",
                params![],
                |r| r.get(0),
            )
            .unwrap();
        assert!(indexes >= 3, "应至少建立 3 个索引，实际 {}", indexes);
        // 重复打开应保持幂等。
        drop(conn);
        let _ = open_db(&tmp.db_path()).unwrap();
    }

    #[test]
    fn test_insert_and_list_roundtrip() {
        let tmp = TempDir::new("roundtrip");
        let conn = open_db(&tmp.db_path()).unwrap();
        let mut p = sample(0, "主题A");
        let id = save_project(&conn, &p).unwrap();
        assert!(id > 0);
        p.id = id;

        let list = list_projects(&conn, 10).unwrap();
        assert_eq!(list.len(), 1);
        let got = &list[0];
        assert_eq!(got.id, id);
        assert_eq!(got.topic, "主题A");
        assert_eq!(got.title, p.title);
        assert_eq!(got.scenes_json, p.scenes_json);
        assert_eq!(got.mode, "graphic");
        assert_eq!(got.status, "draft");
        assert_eq!(got.qc_ok, Some(true));
        assert_eq!(got.charged_seconds, 12.5);
        assert_eq!(got.duration_sec, 30.0);
        assert!(!got.updated_at.is_empty());
    }

    #[test]
    fn test_update_preserves_created_at_and_bumps_updated_at() {
        let tmp = TempDir::new("update");
        let conn = open_db(&tmp.db_path()).unwrap();
        let mut p = sample(0, "主题B");
        let id = save_project(&conn, &p).unwrap();
        conn.execute(
            "UPDATE projects SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?1",
            params![id],
        )
        .unwrap();

        p.id = id;
        p.topic = "主题B已改".to_string();
        p.qc_ok = None;
        let ret = save_project(&conn, &p).unwrap();
        assert_eq!(ret, id);

        let (created, updated, topic, qc_ok): (String, String, String, Option<i32>) = conn
            .query_row(
                "SELECT created_at, updated_at, topic, qc_ok FROM projects WHERE id=?1",
                params![id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .unwrap();
        assert_eq!(created, p.created_at);
        assert_ne!(updated, "2000-01-01T00:00:00+00:00");
        assert_eq!(topic, "主题B已改");
        assert_eq!(qc_ok, None);

        let count: i64 = conn
            .query_row("SELECT COUNT(*) FROM projects", params![], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 1, "UPDATE 不应新增行");
    }

    /// 记录被删后再保存（id 指向已不存在的行）必须退化为新增，不能静默失效。
    #[test]
    fn test_save_after_delete_falls_back_to_insert() {
        let tmp = TempDir::new("save_after_delete");
        let conn = open_db(&tmp.db_path()).unwrap();
        let id = save_project(&conn, &sample(0, "会被删")).unwrap();
        delete_project(&conn, id).unwrap();
        assert!(list_projects(&conn, 10).unwrap().is_empty());

        let mut p = sample(id, "删后重建");
        let new_id = save_project(&conn, &p).unwrap();
        assert_ne!(new_id, id, "应插入新行，而不是返回已删除的 id");
        let list = list_projects(&conn, 10).unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].topic, "删后重建");
        p.id = new_id;
    }

    #[test]
    fn test_error_field_roundtrip() {
        let tmp = TempDir::new("error_field");
        let conn = open_db(&tmp.db_path()).unwrap();
        let mut p = sample(0, "失败记录");
        p.status = "failed".to_string();
        p.error = "渲染超时".to_string();
        let id = save_project(&conn, &p).unwrap();
        let list = list_projects(&conn, 10).unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].id, id);
        assert_eq!(list[0].status, "failed");
        assert_eq!(list[0].error, "渲染超时");
    }

    #[test]
    fn test_delete_project() {
        let tmp = TempDir::new("delete");
        let conn = open_db(&tmp.db_path()).unwrap();
        let id = save_project(&conn, &sample(0, "待删")).unwrap();
        delete_project(&conn, id).unwrap();
        assert!(list_projects(&conn, 10).unwrap().is_empty());
        // 删除不存在的 id 应静默成功。
        delete_project(&conn, 999_999).unwrap();
    }

    #[test]
    fn test_list_order_by_updated_at_desc() {
        let tmp = TempDir::new("order");
        let conn = open_db(&tmp.db_path()).unwrap();
        let old_id = save_project(&conn, &sample(0, "旧")).unwrap();
        let new_id = save_project(&conn, &sample(0, "新")).unwrap();
        conn.execute(
            "UPDATE projects SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?1",
            params![old_id],
        )
        .unwrap();
        conn.execute(
            "UPDATE projects SET updated_at='2025-01-01T00:00:00+00:00' WHERE id=?1",
            params![new_id],
        )
        .unwrap();

        let list = list_projects(&conn, 10).unwrap();
        assert_eq!(list.len(), 2);
        assert_eq!(list[0].id, new_id);
        assert_eq!(list[1].id, old_id);

        let one = list_projects(&conn, 1).unwrap();
        assert_eq!(one.len(), 1);
        assert_eq!(one[0].id, new_id);
        assert!(tmp.path().join("history.sqlite").exists());
    }
}
