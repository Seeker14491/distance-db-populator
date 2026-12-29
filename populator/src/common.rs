use serde::Deserialize;
use serde_json::Value as JsonValue;
use serde_with::{DisplayFromStr, serde_as};

#[derive(Debug, Clone, Default)]
pub struct DistanceData {
    pub levels: Vec<Level>,
    pub users: Vec<User>,
}

impl DistanceData {
    pub fn new() -> Self {
        DistanceData::default()
    }
}

#[derive(Debug, Clone, Default)]
pub struct Level {
    pub id: i64,
    /// The name the game shows: the title of a workshop level.
    pub name: String,
    /// The level's filename, including the `.bytes` extension.
    pub filename: String,
    pub is_sprint: bool,
    pub is_challenge: bool,
    pub is_stunt: bool,
    pub workshop_level_details: Option<(PublishedFileDetailsSubset, JsonValue)>,
    /// The entries of the level's Sprint leaderboard. `None` if the level doesn't have that mode, or
    /// if they couldn't be downloaded, in which case the ones in the database are kept. The same goes
    /// for the other modes.
    pub sprint_entries: Option<Vec<TimeLeaderboardEntry>>,
    pub challenge_entries: Option<Vec<TimeLeaderboardEntry>>,
    pub stunt_entries: Option<Vec<ScoreLeaderboardEntry>>,
}

impl Level {
    /// The filename without the `.bytes` extension, which the leaderboard names are made from. A
    /// filename without that extension is used whole.
    pub fn file_stem(&self) -> &str {
        self.filename
            .strip_suffix(".bytes")
            .unwrap_or(&self.filename)
    }
}

#[serde_as]
#[derive(Debug, Clone, Deserialize)]
pub struct PublishedFileDetailsSubset {
    #[serde_as(as = "DisplayFromStr")]
    #[serde(rename = "publishedfileid")]
    pub published_file_id: i64,

    #[serde_as(as = "DisplayFromStr")]
    pub creator: u64,

    pub filename: String,

    #[serde_as(as = "DisplayFromStr")]
    pub file_size: i64,
    pub title: String,
    pub tags: Vec<Tag>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Tag {
    pub tag: String,
}

#[derive(Debug, Copy, Clone)]
pub struct TimeLeaderboardEntry {
    pub steam_id: u64,
    pub time: i32,
    pub rank: u32,
    pub has_replay: bool,
    /// Steam's ID of the replay file, if there is one.
    pub replay_ugc_id: Option<u64>,
}

#[derive(Debug, Copy, Clone)]
pub struct ScoreLeaderboardEntry {
    pub steam_id: u64,
    pub score: i32,
    pub rank: u32,
    pub has_replay: bool,
    /// Steam's ID of the replay file, if there is one.
    pub replay_ugc_id: Option<u64>,
}

#[derive(Debug, Clone)]
pub struct User {
    pub steam_id: u64,
    pub name: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn file_stem(filename: &str) -> String {
        let level = Level {
            filename: filename.to_owned(),
            ..Level::default()
        };
        level.file_stem().to_owned()
    }

    #[test]
    fn file_stem_drops_the_extension() {
        assert_eq!(
            file_stem("Storm 2 Neon Thunder.bytes"),
            "Storm 2 Neon Thunder"
        );
        assert_eq!(file_stem("x.bytes"), "x");
        assert_eq!(file_stem(".bytes"), "");
    }

    #[test]
    fn file_stem_is_the_whole_filename_without_the_extension() {
        assert_eq!(file_stem("level"), "level");
        assert_eq!(file_stem("level.txt"), "level.txt");
        assert_eq!(file_stem("ab"), "ab");
        assert_eq!(file_stem(""), "");
    }
}
