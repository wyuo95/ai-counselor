"""샘플 기억 불러오기.

sample_data/memory_sample.json 의 지난 상담 기억 2개를 DB에 넣는다.
처음 실행해 볼 때 "지난 대화를 기억하는지"를 바로 확인할 수 있다.

실행: python seed_sample.py
"""
import json

from counselor import config, db, sentiment

SAMPLE = config.BASE_DIR / "sample_data" / "memory_sample.json"


def main() -> None:
    db.init_db()
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    user_id = data["user_id"]
    if db.list_memories(user_id):
        print(f"{user_id}의 기억이 이미 있어서 샘플을 넣지 않았어요.")
        return
    for s in data["sessions"]:
        session_id = db.create_session(user_id)
        db.close_session(session_id)
        with db.connect() as conn:  # 샘플 날짜로 맞춘다
            conn.execute("UPDATE sessions SET started_at = ?, ended_at = ? WHERE id = ?",
                         (s["date"] + "T20:00:00", s["date"] + "T20:30:00", session_id))
        db.add_memory(user_id, session_id, s["summary"], s["key_topics"], s["notable_facts"],
                      s["sentiment_avg"], s["turn_count"],
                      emotion_trend=sentiment.trend([], s["sentiment_avg"]),
                      key_quote=s.get("key_quote", ""), follow_up=s.get("follow_up", ""),
                      date=s["date"])
    print(f"샘플 기억 {len(data['sessions'])}개를 {user_id}에게 넣었어요. 이제 python app.py 로 실행해 보세요.")


if __name__ == "__main__":
    main()
