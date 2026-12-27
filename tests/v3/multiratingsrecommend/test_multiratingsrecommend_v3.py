from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Generic, Optional, TypeVar

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect as sa_inspect, select
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[3]
V3_PLUGINS_ROOT = REPO_ROOT / "plugins.v3"

_OPEN_STUB_ENGINES: list[Any] = []


@pytest.fixture(autouse=True)
def _dispose_stub_db_engines():
    """Dispose all SQLite engines created by stubbed app.sdk.database after each test."""
    yield
    while _OPEN_STUB_ENGINES:
        engine = _OPEN_STUB_ENGINES.pop()
        try:
            engine.dispose()
        except Exception:
            pass


class _FakeMediaInfo:
    def __init__(self, **kwargs: Any) -> None:
        self.media_source = kwargs.get("media_source")
        self.media_id = kwargs.get("media_id")
        self.type = kwargs.get("type")
        self.title = kwargs.get("title")
        self.original_title = kwargs.get("original_title")
        self.en_title = kwargs.get("en_title")
        self.names = kwargs.get("names", [])
        self.year = kwargs.get("year")
        self.season = kwargs.get("season")
        self.tmdb_id = kwargs.get("tmdb_id")
        self.douban_id = kwargs.get("douban_id")
        self.imdb_id = kwargs.get("imdb_id")
        self.bangumi_id = kwargs.get("bangumi_id")
        self.vote_average = kwargs.get("vote_average")
        self.vote_count = kwargs.get("vote_count")
        self.release_date = kwargs.get("release_date")
        self.first_air_date = kwargs.get("first_air_date")
        self.overview = kwargs.get("overview", "")
        self.tagline = kwargs.get("tagline", "")
        self.douban_info = kwargs.get("douban_info")
        self.bangumi_info = kwargs.get("bangumi_info")

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    def from_dict(self, data: dict[str, Any]) -> None:
        self.__dict__.update(data)

    def set_douban_info(self, info: dict[str, Any]) -> None:
        self.douban_info = info
        if info.get("id"):
            self.douban_id = str(info["id"])

    def set_bangumi_info(self, info: dict[str, Any]) -> None:
        self.bangumi_info = info
        if info.get("id"):
            self.bangumi_id = int(info["id"])


class _FakeMusicInfo:
    def __init__(self, **kwargs: Any) -> None:
        self.media_source = kwargs.get("media_source")
        self.media_id = kwargs.get("media_id")
        self.title = kwargs.get("title", "Track")
        self.type = kwargs.get("type")


def _ensure_stub_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> SimpleNamespace:
    for name in list(sys.modules):
        if name == "app.plugins.multiratingsrecommend" or name.startswith("app.plugins.multiratingsrecommend."):
            monkeypatch.delitem(sys.modules, name, raising=False)

    state = SimpleNamespace(
        tmdb_info_calls=[],
        convert_calls=[],
        cache_clears=[],
        modules={},
    )

    if "app.schemas.response" in sys.modules and "app.sdk.plugin" in sys.modules and "app.chain.media" in sys.modules:
        return state

    T = TypeVar("T")

    class Response(BaseModel, Generic[T]):
        success: bool
        message: str = ""
        data: Optional[T] = None

    class MediaType(Enum):
        MOVIE = "电影"
        TV = "电视剧"
        MUSIC = "音乐"
        UNKNOWN = "未知"

    class MediaSource(str, Enum):
        TMDB = "themoviedb"
        Douban = "douban"
        Bangumi = "bangumi"
        AniList = "anilist"
        IMDb = "imdb"
        MusicBrainz = "musicbrainz"
        TheAudioDB = "theaudiodb"
        DoubanMusic = "doubanmusic"

        @classmethod
        def _missing_(cls, value: object) -> Optional["MediaSource"]:
            if not isinstance(value, str):
                return None
            norm = value.strip().casefold()
            return {"tmdb": cls.TMDB}.get(norm)

    class ActionExecution(BaseModel):
        action: Optional[str] = None
        result: Optional[bool] = None
        message: Optional[str] = None

    class _Logger:
        def info(self, *_a: Any, **_kw: Any) -> None:
            pass

        def warning(self, *_a: Any, **_kw: Any) -> None:
            pass

        def error(self, *_a: Any, **_kw: Any) -> None:
            pass

        def debug(self, *_a: Any, **_kw: Any) -> None:
            pass

    class _FakeModuleManager:
        def get_running_modules(self, method: str):
            return list(state.modules.get(method, []))

    class _PluginDBHandle:
        def __init__(self, db_path: Path) -> None:
            self.plugin_id = "MultiRatingsRecommend"
            self.db_path = db_path
            self.schema = None
            self.owns_engine = True
            self.engine = create_engine(f"sqlite:///{db_path}", future=True)
            _OPEN_STUB_ENGINES.append(self.engine)
            self.session_factory = sessionmaker(bind=self.engine)
            self.scoped_session_factory = scoped_session(self.session_factory)

        def session(self) -> Session:
            return self.session_factory()

        def scoped_session(self) -> Session:
            return self.scoped_session_factory()

        def dispose(self) -> None:
            self.scoped_session_factory.remove()
            self.engine.dispose()

    def _plugin_declarative_base():
        class _PluginBaseModel(DeclarativeBase):
            pass

        return _PluginBaseModel

    class _FakePluginBase:
        def __init__(self) -> None:
            self._data: dict[str, Any] = {}
            self._db_handle: Optional[_PluginDBHandle] = None
            self.chain = SimpleNamespace(modulemanager=_FakeModuleManager())

        def update_config(self, _conf: dict[str, Any]) -> None:
            pass

        def save_data(self, key: str, value: Any) -> None:
            self._data[key] = value

        def get_data(self, key: str) -> Any:
            return self._data.get(key)

        def del_data(self, key: str) -> None:
            self._data.pop(key, None)

        def get_data_path(self) -> Path:
            return tmp_path

        def get_database(self) -> _PluginDBHandle:
            if self._db_handle is None:
                self._db_handle = _PluginDBHandle(tmp_path / "plugin.db")
            return self._db_handle

    class _FakeMediaChain:
        async def async_tmdb_info(self, tmdbid: int, mtype: Any, season: Optional[int] = None):
            state.tmdb_info_calls.append((tmdbid, mtype, season))
            return {"id": tmdbid, "vote_average": 8.4, "external_ids": {"imdb_id": "tt1234567"}}

        async def async_convert_media_identity(
            self,
            target_source: Any,
            media_source: Any,
            media_id: str,
            mtype: Any = None,
            season: Optional[int] = None,
        ):
            state.convert_calls.append((target_source, media_source, media_id, mtype, season))
            if target_source == MediaSource.TMDB and media_source == MediaSource.AniList:
                return {"id": 999, "vote_average": 8.1}
            return None

        async def async_douban_info(self, doubanid: str, mtype: Any = None, raise_exception: bool = False):
            return None

        async def async_bangumi_info(self, bangumiid: int):
            return {"id": bangumiid, "name": "Test Anime"}

        async def async_match_tmdbinfo(self, name: str, mtype: Any = None, year: Any = None, season: Any = None):
            return None

    class _FakeRecommendChain:
        @staticmethod
        def anilist_trending():
            pass

        anilist_trending.cache_clear = lambda: state.cache_clears.append("anilist_trending")

    class _AsyncRequestUtils:
        def __init__(self, **_kwargs: Any) -> None:
            pass

    def normalize_media_source(value: Any):
        if isinstance(value, MediaSource):
            return value
        if not isinstance(value, str):
            return None
        try:
            return MediaSource(value.strip().casefold())
        except ValueError:
            return None

    def resolve_media_identity(media: Any = None, media_source: Any = None, media_id: Any = None):
        src = media_source if media_source is not None else getattr(media, "media_source", None)
        mid = media_id if media_id is not None else getattr(media, "media_id", None)
        norm = normalize_media_source(src)
        if not norm or mid in (None, "", 0, "0"):
            return None, None
        return norm, str(mid).strip()

    def _pkg(name: str, is_plugins: bool = False) -> types.ModuleType:
        mod = types.ModuleType(name)
        mod.__path__ = [str(V3_PLUGINS_ROOT)] if is_plugins else []
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    _pkg("app")
    _pkg("app.chain")
    _pkg("app.schemas")
    _pkg("app.sdk")
    _pkg("app.plugins", is_plugins=True)

    mc_mod = types.ModuleType("app.chain.media")
    mc_mod.MediaChain = _FakeMediaChain
    monkeypatch.setitem(sys.modules, "app.chain.media", mc_mod)

    rc_mod = types.ModuleType("app.chain.recommend")
    rc_mod.RecommendChain = _FakeRecommendChain
    monkeypatch.setitem(sys.modules, "app.chain.recommend", rc_mod)

    resp_mod = types.ModuleType("app.schemas.response")
    resp_mod.Response = Response
    monkeypatch.setitem(sys.modules, "app.schemas.response", resp_mod)

    types_mod = types.ModuleType("app.schemas.types")
    types_mod.MediaSource = MediaSource
    types_mod.MediaType = MediaType
    monkeypatch.setitem(sys.modules, "app.schemas.types", types_mod)

    wf_mod = types.ModuleType("app.schemas.workflow")
    wf_mod.ActionExecution = ActionExecution
    monkeypatch.setitem(sys.modules, "app.schemas.workflow", wf_mod)

    log_mod = types.ModuleType("app.sdk.logging")
    log_mod.logger = _Logger()
    monkeypatch.setitem(sys.modules, "app.sdk.logging", log_mod)

    db_mod = types.ModuleType("app.sdk.database")
    db_mod.plugin_declarative_base = _plugin_declarative_base
    monkeypatch.setitem(sys.modules, "app.sdk.database", db_mod)

    media_mod = types.ModuleType("app.sdk.media")
    media_mod.MediaInfo = _FakeMediaInfo
    media_mod.MusicInfo = _FakeMusicInfo
    media_mod.normalize_media_source = normalize_media_source
    media_mod.resolve_media_identity = resolve_media_identity
    monkeypatch.setitem(sys.modules, "app.sdk.media", media_mod)

    net_mod = types.ModuleType("app.sdk.network")
    net_mod.AsyncRequestUtils = _AsyncRequestUtils
    monkeypatch.setitem(sys.modules, "app.sdk.network", net_mod)

    plugin_mod = types.ModuleType("app.sdk.plugin")
    plugin_mod._PluginBase = _FakePluginBase
    monkeypatch.setitem(sys.modules, "app.sdk.plugin", plugin_mod)

    return state


def _load_plugin(
    monkeypatch: pytest.MonkeyPatch,
    config: dict[str, Any] | None = None,
    tmp_path: Path | None = None,
):
    assert tmp_path is not None, "tmp_path must be passed for test isolation"
    state = _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.multiratingsrecommend")
    plugin = mod.MultiRatingsRecommend()
    cfg = {
        "enable": True,
        "enable_douban": False,
        "enable_imdb": False,
        "prewarm_list_cache_on_startup": False,
    }
    if config:
        cfg.update(config)
    plugin.init_plugin(cfg)
    return mod, plugin, state


def test_metadata_version_and_icon_sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        pkg_v3 = json.loads((REPO_ROOT / "package.v3.json").read_text(encoding="utf-8"))["MultiRatingsRecommend"]
        pkg_v2 = json.loads((REPO_ROOT / "package.v2.json").read_text(encoding="utf-8"))["MultiRatingsRecommend"]

        assert plugin.plugin_version == "3.3.1"
        assert plugin.plugin_desc == pkg_v3["description"]
        assert plugin.auth_level == pkg_v3["level"] == 1
        assert plugin.plugin_icon == pkg_v3["icon"] == "Moviepilot_A.png"
        assert pkg_v3["version"] == plugin.plugin_version
        assert pkg_v3["system_version"] == ">=3.0.0"
        assert list(pkg_v3["history"].keys())[:5] == ["v3.3.1", "v3.3.0", "v3.2.0", "v3.1.1", "v3.1.0"]
        assert pkg_v2.get("v3") is False
        assert plugin._workflow_auto_filter_enable is False
    finally:
        plugin.close()


def test_rating_priority_and_tagline_baseline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        assert plugin._select_primary_rating({"TMDB": 8.2, "豆瓣": 6.4, "IMDb": 7.5, "Bangumi": 7.0}) == 6.4
        assert plugin._select_primary_rating({"TMDB": 5.5, "豆瓣": 7.8, "IMDb": 7.5}) == 5.5
        assert plugin._select_primary_rating({"IMDb": 7.9, "Bangumi": 8.8}) == 7.9
        assert plugin._select_primary_rating({"Bangumi": 8.8}) == 8.8

        ordered = plugin._display_ratings({"Bangumi": 8.8, "IMDb": 7.9, "豆瓣": 6.4, "TMDB": 8.2})
        assert [label for label, _ in ordered] == ["TMDB", "豆瓣", "IMDb", "Bangumi"]
        assert plugin._merge_rating_tagline(ordered) == "TMDB 8.2 / 豆瓣 6.4 / IMDb 7.9 / Bangumi 8.8"
    finally:
        plugin.close()


def test_douban_recognize_uses_v3_media_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(
        monkeypatch,
        {"enable_douban": True, "enable_douban_web_fallback": False},
        tmp_path=tmp_path,
    )
    try:
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        MediaType = sys.modules["app.schemas.types"].MediaType
        captured: list[dict[str, Any]] = []

        class _FakeDoubanMod:
            def get_priority(self) -> int:
                return 10

            async def async_recognize_media(self, media_source=None, media_id=None, mtype=None, cache=True):
                captured.append(
                    {"media_source": media_source, "media_id": media_id, "mtype": mtype, "cache": cache}
                )
                return _FakeMediaInfo(douban_info={"id": "1295644", "rating": {"value": 9.4}})

        state.modules["async_recognize_media"] = [_FakeDoubanMod()]
        info = asyncio.run(plugin._get_douban_info_by_id("1295644", MediaType.MOVIE, allow_web_fallback=False))
        assert info is not None
        assert info["rating"]["value"] == 9.4
        assert captured == [
            {"media_source": MediaSource.Douban, "media_id": "1295644", "mtype": MediaType.MOVIE, "cache": False}
        ]
    finally:
        plugin.close()


def test_fallback_media_item_accepts_v3_kwargs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        MediaType = sys.modules["app.schemas.types"].MediaType
        res = asyncio.run(
            plugin._fallback_media_item(
                None,
                media_source=MediaSource.Bangumi,
                media_id="424242",
                mtype=MediaType.TV,
            )
        )
        assert res is not None
        assert res.bangumi_id == 424242
    finally:
        plugin.close()


def test_music_passthrough_and_kwargs_filtering(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        MediaType = sys.modules["app.schemas.types"].MediaType
        track = _FakeMusicInfo(media_source=MediaSource.MusicBrainz, media_id="mb-1", type=MediaType.MUSIC)

        class _StrictMod:
            def get_priority(self) -> int:
                return 1

            async def async_recognize_media(self, media_source=None, media_id=None, mtype=None):
                return track

            async def async_anilist_trending(self, page: int = 1, count: int = 20):
                return [track]

        state.modules["async_recognize_media"] = [_StrictMod()]
        state.modules["async_anilist_trending"] = [_StrictMod()]

        # Extra raise_exception kwarg is filtered cleanly without TypeError
        got_item = asyncio.run(
            plugin._handle_async_media_item(
                "async_recognize_media",
                media_source=MediaSource.MusicBrainz,
                media_id="mb-1",
                mtype=MediaType.MUSIC,
                raise_exception=False,
            )
        )
        assert got_item is track

        got_list = asyncio.run(
            plugin._handle_async_media_list(
                "async_anilist_trending",
                page=1,
                count=20,
                raise_exception=False,
            )
        )
        assert isinstance(got_list, tuple)
        assert got_list == (track,)
    finally:
        plugin.close()


def test_anilist_module_registration_and_tmdb_conversion(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        MediaType = sys.modules["app.schemas.types"].MediaType
        modules = plugin.get_module()
        for name in (
            "anilist_trending",
            "async_anilist_trending",
            "anilist_popular_this_season",
            "async_anilist_discover",
            "anilist_recommendations",
            "async_anilist_person_credits",
        ):
            assert name in modules

        media = _FakeMediaInfo(
            media_source=MediaSource.AniList,
            media_id="154587",
            type=MediaType.TV,
            title="Frieren",
        )
        detail = asyncio.run(plugin._resolve_tmdb_detail(media))
        assert detail is not None
        assert detail["id"] == 999
        assert (MediaSource.TMDB, MediaSource.AniList, "154587", MediaType.TV, None) in state.convert_calls
        assert (999, MediaType.TV, None) in state.tmdb_info_calls
    finally:
        plugin.close()


def test_api_envelope_contracts_and_lifecycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    apis = {item["path"]: item for item in plugin.get_api()}
    for path in ("/imdb/status", "/imdb/rebuild", "/imdb/unblock"):
        assert apis[path]["auth"] == "apikey"
        assert "response_model" in apis[path]

    status = plugin.api_imdb_status()
    assert status.success is True
    assert isinstance(status.data, dict)

    unblock = plugin.api_imdb_unblock()
    assert unblock.success is True
    assert isinstance(unblock.data, dict)

    # Tuple-based cache key is hashable and stable across page defaults
    k1 = plugin._build_list_cache_key("tmdb_trending", (), {})
    k2 = plugin._build_list_cache_key("tmdb_trending", (), {"page": 1})
    assert isinstance(k1, tuple)
    assert k1 == k2

    # Shared runner starts, supports run_if_running, cancels pending tasks, and restarts cleanly
    assert plugin._run_async(asyncio.sleep(0, result="ok")) == "ok"
    assert plugin._shared_runner.run_if_running(asyncio.sleep(0, result="yes")) is True
    pending = plugin._shared_runner.submit(asyncio.sleep(30))
    thread = plugin._shared_runner._thread
    plugin.close()
    assert thread is None or not thread.is_alive()
    assert pending.cancelled() or pending.done()
    assert plugin._shared_runner.run_if_running(asyncio.sleep(0, result="nope")) is False
    assert plugin._run_async(asyncio.sleep(0, result="restarted")) == "restarted"
    plugin.close()


def test_music_list_short_circuit_returns_tuple(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        MediaType = sys.modules["app.schemas.types"].MediaType
        track = _FakeMusicInfo(media_source=MediaSource.MusicBrainz, media_id="mb-2", type=MediaType.MUSIC)

        class _MusicMod:
            def get_priority(self) -> int:
                return 1

            def search_medias(self, mtype=None, media_source=None):
                return [track]

            async def async_search_medias(self, mtype=None, media_source=None):
                return [track]

        state.modules["search_medias"] = [_MusicMod()]
        state.modules["async_search_medias"] = [_MusicMod()]

        sync_res = plugin._handle_sync_media_list("search_medias", mtype=MediaType.MUSIC)
        assert isinstance(sync_res, tuple)
        assert sync_res == (track,)

        async_res = asyncio.run(
            plugin._handle_async_media_list("async_search_medias", media_source=MediaSource.MusicBrainz)
        )
        assert isinstance(async_res, tuple)
        assert async_res == (track,)
    finally:
        plugin.close()


def test_fetch_medias_marker_survives_hot_reload(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        fake_wf_mod = types.ModuleType("app.workflow.actions.fetch_medias")

        class _FakeFetchAction:
            def execute(self):
                return mod._WORKFLOW_FETCH_ACTIVE.get()

        fake_wf_mod.FetchMediasAction = _FakeFetchAction
        monkeypatch.setitem(sys.modules, "app.workflow.actions.fetch_medias", fake_wf_mod)

        # Initial wrap
        mod._FETCH_MEDIAS_WRAPPED = False
        mod._install_fetch_medias_marker()
        original_cv = mod._WORKFLOW_FETCH_ACTIVE
        assert _FakeFetchAction().execute() is True

        # Simulate hot-reload: new ContextVar and flag reset
        from contextvars import ContextVar

        mod._WORKFLOW_FETCH_ACTIVE = ContextVar("reloaded_cv", default=False)
        mod._FETCH_MEDIAS_WRAPPED = False
        mod._install_fetch_medias_marker()
        assert mod._WORKFLOW_FETCH_ACTIVE is original_cv
        assert _FakeFetchAction().execute() is True
    finally:
        plugin.close()


def test_kwarg_filter_freeze_and_rebuild_contract(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        # POSITIONAL_ONLY must be rejected by _filter_callable_kwargs
        def _fn(pos_only, /, normal=1, *, kw_only=2):
            return pos_only, normal, kw_only

        filtered = plugin._filter_callable_kwargs(
            _fn, {"pos_only": 1, "normal": 2, "kw_only": 3, "extra": 4}
        )
        assert filtered == {"normal": 2, "kw_only": 3}

        # _freeze distinguishes bool from int and handles sets deterministically
        assert plugin._freeze(True) != plugin._freeze(1)
        assert plugin._freeze(False) != plugin._freeze(0)
        assert plugin._freeze({"b", "a"}) == plugin._freeze({"a", "b"})

        # api_imdb_rebuild returns Response envelope
        rebuild_resp = plugin.api_imdb_rebuild()
        assert isinstance(rebuild_resp.success, bool)
        assert isinstance(rebuild_resp.data, dict)
        assert "started" in rebuild_resp.data

        # _is_music_request matches string "音乐" / "music"
        assert plugin._is_music_request({"mtype": "音乐"}) is True
        assert plugin._is_music_request({"mtype": "music"}) is True

        # _resolve_identity_pair rejects unnormalizable truthy resolved_source
        assert plugin._resolve_identity_pair(media_source="not_a_valid source!", media_id="123") == (None, None)

        # IMDb media_source backfill normalizes imdb_id
        MediaSource = sys.modules["app.schemas.types"].MediaSource
        imdb_media = _FakeMediaInfo(media_source=MediaSource.IMDb, media_id="TT1234567", title="NormTest")
        plugin._enable_imdb = False
        asyncio.run(plugin._enrich_media(imdb_media, enrich_context="list"))
        assert imdb_media.imdb_id == "tt1234567"

        # _SharedAsyncRunner self-loop guards close coroutine cleanly without hanging
        async def _inside_loop_check():
            with pytest.raises(RuntimeError):
                plugin._shared_runner.run(asyncio.sleep(0))
            assert plugin._shared_runner.run_if_running(asyncio.sleep(0)) is False
        plugin._run_async(_inside_loop_check())
    finally:
        plugin.close()


def test_shared_async_runner_stop_error_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import warnings

    mod, plugin, _state = _load_plugin(monkeypatch, tmp_path=tmp_path)
    try:
        # 1. Scheduling failure closes drain_coro without RuntimeWarning
        runner = mod._SharedAsyncRunner()
        assert runner.run(asyncio.sleep(0, result="ready")) == "ready"
        closed_coros: list[object] = []
        orig_close_coro = mod._close_coro

        def _track_close(coro):
            closed_coros.append(coro)
            return orig_close_coro(coro)

        real_rcts = asyncio.run_coroutine_threadsafe

        def _fail_rcts(coro, loop):
            raise RuntimeError("sched fail")

        with monkeypatch.context() as mp:
            mp.setattr(mod, "_close_coro", _track_close)
            mp.setattr(asyncio, "run_coroutine_threadsafe", _fail_rcts)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", RuntimeWarning)
                thread = runner._thread
                runner.stop()
        assert not [w for w in caught if issubclass(w.category, RuntimeWarning)]
        assert len(closed_coros) == 1
        assert thread is None or not thread.is_alive()

        # 2. Drain wait timeout cancels future and does NOT call _close_coro on scheduled coroutine
        closed_coros.clear()
        runner2 = mod._SharedAsyncRunner()
        assert runner2.run(asyncio.sleep(0, result="ready2")) == "ready2"
        cancel_calls: list[bool] = []

        class _TimeoutFutureProxy:
            def __init__(self, inner):
                self._inner = inner

            def result(self, timeout=None):
                # Wait for the real coroutine to settle so the test doesn't leave a
                # cancelled-before-first-step coroutine behind when the loop stops.
                self._inner.result(timeout=1.5)
                raise TimeoutError("simulated drain timeout")

            def cancel(self):
                cancel_calls.append(True)
                return self._inner.cancel()

        def _proxy_rcts(coro, loop):
            return _TimeoutFutureProxy(real_rcts(coro, loop))

        with monkeypatch.context() as mp:
            mp.setattr(mod, "_close_coro", _track_close)
            mp.setattr(asyncio, "run_coroutine_threadsafe", _proxy_rcts)
            with warnings.catch_warnings(record=True) as caught2:
                warnings.simplefilter("always", RuntimeWarning)
                thread2 = runner2._thread
                runner2.stop()
        assert not [w for w in caught2 if issubclass(w.category, RuntimeWarning)]
        assert cancel_calls == [True]
        assert closed_coros == []
        assert thread2 is None or not thread2.is_alive()
    finally:
        plugin.close()


def test_dashboard_widgets_and_agent_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import threading
    import time as _time
    from typing import ClassVar
    from pydantic import BaseModel

    secret_omdb_key = "secret-omdb-key-123"
    fake_dataset_file = tmp_path / "title.ratings.tsv.gz"
    fake_dataset_file.write_bytes(b"fake")
    _mod, plugin, _state = _load_plugin(
        monkeypatch,
        config={
            "omdb_api_key": secret_omdb_key,
            "enable_imdb": True,
        },
        tmp_path=tmp_path,
    )
    plugin._imdb_ratings_path = str(fake_dataset_file)
    try:
        plugin._imdb_blocked_until = _time.time() + 600
        plugin._imdb_block_reason = "rate limited"
        plugin._douban_blocked_until = _time.time() + 600
        plugin._external_douban_status = (
            "最近错误：GET HTTPS://user:pass@ext.example/api?APIKEY=leak1&id=42#token=fragsec&tab=1 "
            "AND HTTP://ext.example/p#/view?secret=s2&ok=1 "
            "AND https://ext.example/cap#token=fragqsec?next=/home "
            "AND https://ext.example/cap#/view?a=1?token=multiqsec "
            "AND https://ext.example/app#https://fragdbu:fragdbp@db.example/mp "
            "AND https://ext.example/enc?token%3Dencsec123 "
            "AND https://user:pass@[bad?token=badsec "
            "AND https://ext.example/go?redirect=https%3A%2F%2Fother.example%2F%3Fsecret%3Dnestedsec&ok=2 "
            "AND postgresql://dbu:dbp@db.example/mp "
            f"AND {'a://b?u=' * 250}x failed"
        )

        # Dashboard (empty default key and explicit key)
        assert plugin.get_dashboard_meta() == [{"key": "overview", "name": "全平台低分保护状态"}]
        assert plugin.get_dashboard(key="unknown", user_agent="TestUA") is None
        assert plugin.get_dashboard("") is not None
        dash = plugin.get_dashboard(key="overview", user_agent="TestUA")
        assert dash is not None and len(dash) == 3
        cols, attrs, elements = dash
        assert cols["cols"] == 12 and attrs["refresh"] == 60
        assert isinstance(elements, list) and elements
        assert secret_omdb_key not in json.dumps(dash, ensure_ascii=False)

        # Desktop widgets (empty key, omitted subValue when inactive, blocked tones)
        widgets = plugin.get_widgets()
        assert len(widgets) == 1 and widgets[0]["key"] == "overview"
        assert plugin.get_widget_data("unknown") is None
        wdata = plugin.get_widget_data("")
        assert wdata is not None
        allowed_tones = {"default", "primary", "secondary", "muted", "accent", "success", "warning", "danger"}
        assert len(wdata["metrics"]) <= 8
        by_metric = {m["id"]: m for m in wdata["metrics"]}
        assert "subValue" not in by_metric["imdb_records"]
        assert by_metric["douban_quota"]["tone"] == "danger"
        for m in wdata["metrics"]:
            assert m["value"]
            assert m["tone"] in allowed_tones
        assert len(wdata["items"]) <= 6
        assert secret_omdb_key not in json.dumps(wdata, ensure_ascii=False)

        plugin._imdb_dataset_building = True
        wdata_building = plugin.get_widget_data("overview")
        assert wdata_building is not None
        assert {m["id"]: m for m in wdata_building["metrics"]}["imdb_records"]["subValue"] == "构建中"
        plugin._imdb_dataset_building = False

        # Re-entrant quota date sync lock safety
        plugin._sync_douban_web_quota_date()
        assert isinstance(plugin._try_consume_douban_web_quota(), bool)

        # Missing app.agent.tools.base returns [] gracefully
        monkeypatch.delitem(sys.modules, "app.agent.tools.base", raising=False)
        assert plugin.get_agent_tools() == []

        # Stubbed MoviePilotTool (Pydantic v2 BaseModel)
        agent_pkg = types.ModuleType("app.agent")
        agent_pkg.__path__ = []
        tools_pkg = types.ModuleType("app.agent.tools")
        tools_pkg.__path__ = []
        base_mod = types.ModuleType("app.agent.tools.base")

        class _FakeMoviePilotTool(BaseModel):
            name: str = ""
            description: str = ""
            tags: list[str] = []
            require_admin: bool = False
            args_schema: Any = None
            required_channel_scopes: ClassVar[tuple[str, ...]] = ()

            def __init__(self, session_id: str, user_id: str, **kwargs: Any) -> None:
                super().__init__(**kwargs)

            @staticmethod
            async def run_blocking(_bucket: str, func: Any, *args: Any, **kwargs: Any) -> Any:
                return func(*args, **kwargs)

        base_mod.MoviePilotTool = _FakeMoviePilotTool
        monkeypatch.setitem(sys.modules, "app.agent", agent_pkg)
        monkeypatch.setitem(sys.modules, "app.agent.tools", tools_pkg)
        monkeypatch.setitem(sys.modules, "app.agent.tools.base", base_mod)

        tool_classes = plugin.get_agent_tools()
        # Cache hit returns same class objects
        tool_classes_cached = plugin.get_agent_tools()
        assert all(a is b for a, b in zip(tool_classes, tool_classes_cached))
        assert len(tool_classes) == 3
        tools = [cls(session_id="s1", user_id="u1") for cls in tool_classes]
        by_name = {t.name: t for t in tools}
        assert set(by_name.keys()) == {
            "multi_ratings_status",
            "multi_ratings_rebuild_imdb",
            "multi_ratings_unblock_omdb",
        }
        for t in tools:
            assert issubclass(type(t), _FakeMoviePilotTool)
            assert t.require_admin is True
            assert t.required_channel_scopes == ()

        # Default include_diagnostics=False omits diagnostics, redacts dataset_path & URL secrets
        status_default = asyncio.run(by_name["multi_ratings_status"].run())
        status_default_json = json.loads(status_default)
        assert "diagnostics" not in status_default_json["data"]
        assert "dataset_path" not in status_default_json["data"]
        assert status_default_json["data"]["dataset_configured"] is True
        for leaked in ("leak1", "fragsec", "user:pass", "secret=s2", "fragqsec", "multiqsec", "fragdbu:fragdbp", "encsec123", "badsec", "nestedsec", "dbu:dbp"):
            assert leaked not in status_default
        ext_status = status_default_json["data"]["external_douban_status"]
        assert "id=42" in ext_status
        assert "tab=1" in ext_status
        assert "ok=1" in ext_status
        assert "a=1" in ext_status
        assert "ok=2" in ext_status
        assert "[REDACTED_URL]" in ext_status

        status_out = asyncio.run(by_name["multi_ratings_status"].run(include_diagnostics=True))
        status_json = json.loads(status_out)
        assert status_json["success"] is True
        assert status_json["data"]["omdb_blocked"] is True
        assert "diagnostics" in status_json["data"]
        assert secret_omdb_key not in status_out

        # Rebuild & unblock also redact dataset_path & URL secrets (join thread inside monkeypatch context)
        with monkeypatch.context() as mp:
            mp.setattr(plugin, "_ensure_imdb_dataset_index", lambda _p, force=False: tmp_path / "idx.sqlite3")
            mp.setattr(plugin, "_refresh_imdb_dataset_status", lambda: None)
            rebuild_raw = asyncio.run(by_name["multi_ratings_rebuild_imdb"].run())
            if plugin._imdb_dataset_build_thread is not None:
                plugin._imdb_dataset_build_thread.join(timeout=2.0)
        rebuild_out = json.loads(rebuild_raw)
        assert "success" in rebuild_out and "data" in rebuild_out
        assert "dataset_path" not in rebuild_raw
        for leaked in ("leak1", "fragsec", "user:pass", "secret=s2", "fragqsec", "multiqsec", "badsec", "nestedsec", "dbu:dbp"):
            assert leaked not in rebuild_raw

        # thread.start() failure must reset building/thread/status and record error
        class _FailThread:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def start(self) -> None:
                raise RuntimeError("boom start")

        with monkeypatch.context() as mp:
            mp.setattr(_mod, "Thread", _FailThread)
            with pytest.raises(RuntimeError, match="boom start"):
                plugin._schedule_imdb_dataset_index_build(force=True)
        assert plugin._imdb_dataset_building is False
        assert plugin._imdb_dataset_build_thread is None
        assert plugin._imdb_dataset_build_error == "boom start"
        assert plugin._imdb_dataset_status == "索引失败：boom start"

        unblock_raw = asyncio.run(by_name["multi_ratings_unblock_omdb"].run())
        unblock_out = json.loads(unblock_raw)
        assert unblock_out["success"] is True
        assert plugin._imdb_blocked_until == 0
        assert "dataset_path" not in unblock_raw
        for leaked in ("leak1", "fragsec", "user:pass", "secret=s2", "fragqsec", "multiqsec", "badsec", "nestedsec", "dbu:dbp"):
            assert leaked not in unblock_raw

        # Concurrent _schedule_imdb_dataset_index_build(force=True) launches at most 1 build
        started_event = threading.Event()
        release_event = threading.Event()
        build_count = 0
        count_lock = threading.Lock()

        def _blocking_build(_src, force=False):
            nonlocal build_count
            with count_lock:
                build_count += 1
            started_event.set()
            release_event.wait(timeout=2.0)
            return tmp_path / "idx.sqlite3"

        with monkeypatch.context() as mp:
            mp.setattr(plugin, "_ensure_imdb_dataset_index", _blocking_build)
            mp.setattr(plugin, "_refresh_imdb_dataset_status", lambda: None)
            results: list[bool] = []
            res_lock = threading.Lock()

            def _try_sched():
                ok = plugin._schedule_imdb_dataset_index_build(force=True)
                with res_lock:
                    results.append(ok)

            threads = [threading.Thread(target=_try_sched) for _ in range(5)]
            for th in threads:
                th.start()
            started_event.wait(timeout=2.0)
            for th in threads:
                th.join(timeout=2.0)
            release_event.set()
            if plugin._imdb_dataset_build_thread is not None:
                plugin._imdb_dataset_build_thread.join(timeout=2.0)
        assert results.count(True) == 1
        assert build_count == 1

        # Disabled plugin cleanly returns failure JSON on all 3 tools
        plugin._enabled = False
        for tname in ("multi_ratings_status", "multi_ratings_rebuild_imdb", "multi_ratings_unblock_omdb"):
            assert json.loads(asyncio.run(by_name[tname].run()))["success"] is False
        plugin._enabled = True

        # Cache invalidation on MoviePilotTool class identity change + asyncio.to_thread fallback
        class _AltMoviePilotTool(BaseModel):
            name: str = ""
            description: str = ""
            tags: list[str] = []
            require_admin: bool = False
            args_schema: Any = None
            required_channel_scopes: ClassVar[tuple[str, ...]] = ()

            def __init__(self, session_id: str, user_id: str, **kwargs: Any) -> None:
                super().__init__(**kwargs)

        with monkeypatch.context() as mp:
            mp.setattr(base_mod, "MoviePilotTool", _AltMoviePilotTool)
            alt_classes = plugin.get_agent_tools()
            assert alt_classes[0] is not tool_classes[0]
            assert issubclass(alt_classes[0], _AltMoviePilotTool)
            alt_status = alt_classes[0](session_id="s2", user_id="u2")
            alt_out = json.loads(asyncio.run(alt_status.run()))
            assert alt_out["success"] is True
    finally:
        plugin.close()
        assert plugin._agent_tool_classes is None


def test_plugin_database_models_and_legacy_migration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import time as _time

    _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.multiratingsrecommend")
    plugin = mod.MultiRatingsRecommend()
    try:
        assert plugin.get_database_models() == [mod.DoubanRatingRecord, mod.DoubanWebMissRecord]

        now = int(_time.time())
        expired_ts = now - plugin._DOUBAN_WEB_MISS_COOLDOWN_SECONDS - 60

        # Seed legacy PluginData before init_plugin (simulates upgrade from v3.2.0)
        plugin.save_data(
            plugin._DOUBAN_RATING_STORE_KEY,
            {
                "1292052": {"rating": 9.7, "updated_at": now, "source": "legacy"},
                "bad": {"rating": None, "updated_at": now, "source": "skip"},
            },
        )
        plugin.save_data(
            plugin._DOUBAN_WEB_MISS_STATE_KEY,
            {
                "miss_fresh": now,
                "miss_expired": expired_ts,
            },
        )

        # Host runs init_plugin() BEFORE ensure_database(); tables must be created lazily
        plugin.init_plugin({
            "enable": True,
            "enable_douban": True,
            "enable_imdb": False,
            "prewarm_list_cache_on_startup": False,
        })

        # Legacy keys cleared only after DB commit
        assert plugin.get_data(plugin._DOUBAN_RATING_STORE_KEY) is None
        assert plugin.get_data(plugin._DOUBAN_WEB_MISS_STATE_KEY) is None

        handle = plugin.get_database()
        tables = set(sa_inspect(handle.engine).get_table_names())
        assert {"douban_rating_cache", "douban_web_miss_state"}.issubset(tables)

        with handle.session() as session:
            rating_ids = list(session.execute(select(mod.DoubanRatingRecord.douban_id)).scalars().all())
            miss_ids = list(session.execute(select(mod.DoubanWebMissRecord.douban_id)).scalars().all())
        assert rating_ids == ["1292052"]
        assert miss_ids == ["miss_fresh"]

        # Single-row writes must NOT invoke save_data()
        save_calls: list[str] = []
        orig_save = plugin.save_data
        with monkeypatch.context() as mp:
            mp.setattr(plugin, "save_data", lambda k, v: (save_calls.append(k), orig_save(k, v)))
            plugin._remember_douban_rating("26752088", 9.0, "web")
            plugin._mark_douban_web_miss("miss_new")
            plugin._clear_douban_web_miss("miss_fresh")
        assert plugin._DOUBAN_RATING_STORE_KEY not in save_calls
        assert plugin._DOUBAN_WEB_MISS_STATE_KEY not in save_calls

        # Trim limit enforced in DB (advance clock deterministically to verify newest rows are kept)
        with monkeypatch.context() as mp:
            mp.setattr(plugin, "_DOUBAN_RATING_STORE_LIMIT", 2)
            mp.setattr(_time, "time", lambda: now + 10)
            plugin._remember_douban_rating("3000001", 8.1, "s1")
            mp.setattr(_time, "time", lambda: now + 20)
            plugin._remember_douban_rating("3000002", 8.2, "s2")
        with handle.session() as session:
            remaining = {r.douban_id for r in session.execute(select(mod.DoubanRatingRecord)).scalars().all()}
            assert remaining == {"3000001", "3000002"}

        plugin.close()

        # Reload with fresh plugin instance sharing the same plugin.db
        plugin2 = mod.MultiRatingsRecommend()
        plugin2._db_handle = plugin._db_handle
        plugin2.init_plugin({
            "enable": True,
            "enable_douban": True,
            "enable_imdb": False,
            "prewarm_list_cache_on_startup": False,
        })
        assert plugin2._is_recent_douban_web_miss("miss_new") is True
        assert plugin2._is_recent_douban_web_miss("miss_fresh") is False
        assert "3000002" in plugin2._douban_rating_store
        plugin2.close()

        # Fallback when get_database returns None
        plugin_fb = mod.MultiRatingsRecommend()
        with monkeypatch.context() as mp:
            mp.setattr(plugin_fb, "get_database", lambda: None)
            plugin_fb.init_plugin({
                "enable": True,
                "enable_douban": True,
                "enable_imdb": False,
                "prewarm_list_cache_on_startup": False,
            })
            plugin_fb._remember_douban_rating("9999999", 7.7, "fb")
            assert plugin_fb.get_data(plugin_fb._DOUBAN_RATING_STORE_KEY)["9999999"]["rating"] == 7.7
            plugin_fb.close()
    finally:
        plugin.close()
        assert plugin._db_ready_engine is None


def test_plugin_database_hardening_edge_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import time as _time
    from sqlalchemy import BigInteger

    _ensure_stub_host(monkeypatch, tmp_path=tmp_path)
    mod = importlib.import_module("app.plugins.multiratingsrecommend")
    assert isinstance(mod.DoubanRatingRecord.__table__.c.updated_at.type, BigInteger)
    assert isinstance(mod.DoubanWebMissRecord.__table__.c.missed_at.type, BigInteger)

    plugin = mod.MultiRatingsRecommend()
    try:
        now = int(_time.time())
        plugin.init_plugin({
            "enable": True,
            "enable_douban": True,
            "enable_imdb": False,
            "prewarm_list_cache_on_startup": False,
        })

        # 1. Existing newer DB row preserved over older legacy row (distinct key, order-independent)
        #    & >64-char colliding keys migrate cleanly for both ratings and web-miss records
        long_prefix = "9" * 64
        plugin._remember_douban_rating("db_keep_id", 8.8, "db_newer")
        plugin.save_data(
            plugin._DOUBAN_RATING_STORE_KEY,
            {
                "db_keep_id": {"rating": 6.1, "updated_at": now - 600, "source": "legacy_older"},
                long_prefix + "_b": {"rating": 9.3, "updated_at": now + 50, "source": "legacy_long_b"},
                long_prefix + "_a": {"rating": 7.2, "updated_at": now - 500, "source": "legacy_long_a"},
            },
        )
        miss_prefix = "8" * 64
        plugin.save_data(
            plugin._DOUBAN_WEB_MISS_STATE_KEY,
            {
                miss_prefix + "_a": now + 30,
                miss_prefix + "_b": now - 30,
            },
        )
        plugin.init_plugin({
            "enable": True,
            "enable_douban": True,
            "enable_imdb": False,
            "prewarm_list_cache_on_startup": False,
        })
        assert plugin.get_data(plugin._DOUBAN_RATING_STORE_KEY) is None
        assert plugin.get_data(plugin._DOUBAN_WEB_MISS_STATE_KEY) is None
        kept = plugin._build_cached_douban_info("db_keep_id")
        assert kept is not None and kept["rating"]["value"] == 8.8
        cached = plugin._build_cached_douban_info(long_prefix + "_extra")
        assert cached is not None and cached["rating"]["value"] == 9.3
        assert plugin._is_recent_douban_web_miss(miss_prefix + "_extra") is True

        # 2. Failed session.commit() MUST rollback and NOT mutate in-memory caches
        handle = plugin.get_database()
        real_session = handle.session

        class _FailCommitSession:
            def __init__(self, inner):
                self._inner = inner

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def commit(self):
                raise RuntimeError("simulated db commit error")

        plugin._mark_douban_web_miss("existing_miss")
        with monkeypatch.context() as mp:
            mp.setattr(handle, "session", lambda: _FailCommitSession(real_session()))
            with pytest.raises(RuntimeError, match="simulated db commit error"):
                plugin._remember_douban_rating("fail_rating_id", 7.5, "bad")
            with pytest.raises(RuntimeError, match="simulated db commit error"):
                plugin._mark_douban_web_miss("fail_miss_id")
            with pytest.raises(RuntimeError, match="simulated db commit error"):
                plugin._clear_douban_web_miss("existing_miss")
        assert "fail_rating_id" not in plugin._douban_rating_store
        assert "fail_miss_id" not in plugin._douban_web_miss_state
        assert "existing_miss" in plugin._douban_web_miss_state

        # 3. Host missing get_database attribute entirely falls back cleanly (including >64-char keys)
        class _NoDbPlugin(mod.MultiRatingsRecommend):
            get_database = None  # type: ignore[assignment]

        plugin_nodb = _NoDbPlugin()
        fb_long = "7" * 70
        plugin_nodb.save_data(
            plugin_nodb._DOUBAN_RATING_STORE_KEY,
            {
                fb_long + "1": {"rating": 9.1, "updated_at": now + 20, "source": "newer"},
                fb_long + "2": {"rating": 6.0, "updated_at": now - 20, "source": "older"},
            },
        )
        plugin_nodb.save_data(
            plugin_nodb._DOUBAN_WEB_MISS_STATE_KEY,
            {fb_long + "1": now},
        )
        plugin_nodb.init_plugin({
            "enable": True,
            "enable_douban": True,
            "enable_imdb": False,
            "prewarm_list_cache_on_startup": False,
        })
        assert plugin_nodb._build_cached_douban_info(fb_long)["rating"]["value"] == 9.1
        assert plugin_nodb._is_recent_douban_web_miss(fb_long) is True
        plugin_nodb._clear_douban_web_miss(fb_long)
        assert plugin_nodb._is_recent_douban_web_miss(fb_long) is False
        plugin_nodb._remember_douban_rating("8888888", 8.0, "nodb")
        assert plugin_nodb.get_data(plugin_nodb._DOUBAN_RATING_STORE_KEY)["8888888"]["rating"] == 8.0
        plugin_nodb.close()
    finally:
        plugin.close()
        assert plugin._db_ready_engine is None
