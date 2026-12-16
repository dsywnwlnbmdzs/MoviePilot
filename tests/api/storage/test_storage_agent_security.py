"""
验证 Agent 存储浏览只能落在已配置的目录根下。
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import storage as storage_endpoint
from app.application.storage import StorageHelper
from app.schemas.file import FileItem
from app.schemas.system import StorageConf


def _directory(*, download_path="/media/downloads", storage="local", library_path=None, library_storage=None):
    """
    构造最小的目录配置桩。
    """
    return SimpleNamespace(
        download_path=download_path,
        storage=storage,
        library_path=library_path,
        library_storage=library_storage,
    )


@pytest.fixture
def storage_accounts(monkeypatch):
    """
    提供两个路径和文件 ID 都可能相同的账号，配置改序只改变类型别名的首项。
    """
    accounts = [StorageConf(id=f"storage-{suffix}", type="smb") for suffix in ("a", "b")]
    monkeypatch.setattr(StorageHelper, "get_storagies", staticmethod(lambda: accounts))
    return accounts


def test_agent_root_alias_authorizes_only_first_instance(monkeypatch, storage_accounts):
    """
    旧根配置按类型只允许首账号；不能把提供方类型相同当作第二账号的授权。
    """
    monkeypatch.setattr(storage_endpoint.DirectoryHelper, "get_dirs", staticmethod(lambda: [
        _directory(download_path="/library", storage="smb"),
    ]))
    allowed = storage_endpoint._is_agent_storage_path_allowed
    assert allowed(FileItem(storage="storage-a", path="/library/movie"))
    assert allowed(FileItem(storage="smb", path="/library/movie"))
    assert not allowed(FileItem(storage="storage-b", path="/library/movie"))
    assert not allowed(FileItem(storage="storage-missing", path="/library/movie"))
    storage_accounts.reverse()
    assert not allowed(FileItem(storage="storage-a", path="/library/movie"))
    assert allowed(FileItem(storage="storage-b", path="/library/movie"))


def test_agent_uri_is_normalized_before_provider_query(monkeypatch, storage_accounts):
    """
    URI 中的身份和路径必须同时交给实际查询，不能用账号 B 的根授权后查询账号 A。
    """
    monkeypatch.setattr(storage_endpoint.DirectoryHelper, "get_dirs", staticmethod(lambda: [
        _directory(download_path="storage-b:/library", storage="local"),
    ]))
    queried = []

    def get_item(_chain, fileitem):
        """
        记录真实提供方收到的规范身份，而非重复权限解析结果。
        """
        queried.append((fileitem.storage, fileitem.path))
        return fileitem.model_copy(update={"fileid": "same-id"})

    monkeypatch.setattr(storage_endpoint.StorageChain, "get_item", get_item)
    source = FileItem(storage="storage-a", path="storage-b:/library", fileid="same-id")
    verified = storage_endpoint._resolve_verified_storage_item(source)
    assert verified.storage == "storage-b"
    assert queried == [("storage-b", "/library")]
    assert source.storage == "storage-a"
    assert source.path == "storage-b:/library"


def test_agent_query_freezes_alias_before_configuration_reorder(monkeypatch, storage_accounts):
    """
    权限检查后的网络查询始终携带入口 ID，改序不能让相同 fileid 指向另一账号。
    """
    monkeypatch.setattr(storage_endpoint.DirectoryHelper, "get_dirs", staticmethod(lambda: [
        _directory(download_path="/library", storage="storage-a"),
    ]))
    queried = []

    def get_item(_chain, fileitem):
        """
        模拟远端查询期间另一账号成为首项。
        """
        storage_accounts.reverse()
        queried.append(fileitem.storage)
        return fileitem.model_copy()

    monkeypatch.setattr(storage_endpoint.StorageChain, "get_item", get_item)
    source = FileItem(storage="smb", path="/library", fileid="same-id")
    assert storage_endpoint._resolve_verified_storage_item(source).storage == "storage-a"
    assert queried == ["storage-a"]
    assert source.storage == "smb"
    assert not storage_endpoint._storage_identity_matches(
        FileItem(storage="storage-a", fileid="same-id"), FileItem(storage="storage-b", fileid="same-id"),
    )


def test_manage_item_superuser_also_freezes_account(storage_accounts):
    """
    超级管理员保留全路径能力，同时固定本次操作账号，防止授权扫码或卡片改序串号。
    """
    source = FileItem(storage="smb", path="/library")
    result = storage_endpoint._ensure_manage_storage_item(source, SimpleNamespace(is_superuser=True))
    storage_accounts.reverse()
    assert result.storage == "storage-a"
    assert source.storage == "smb"


def test_agent_storage_path_allowlist_rejects_root_and_parent_escape(monkeypatch, tmp_path):
    """
    根目录、配置根外路径和符号链接逃逸都必须被拒绝。
    """
    media_root = tmp_path / "media"
    download_root = media_root / "downloads"
    secret_root = tmp_path / "secret"
    download_root.mkdir(parents=True)
    secret_root.mkdir()
    link = download_root / "escape"
    link.symlink_to(secret_root, target_is_directory=True)
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path=str(download_root))]),
    )

    assert storage_endpoint._is_agent_storage_path_allowed(FileItem(path=str(download_root)))
    assert storage_endpoint._is_agent_storage_path_allowed(FileItem(path=str(download_root / "movie")))
    assert not storage_endpoint._is_agent_storage_path_allowed(FileItem(path=str(media_root)))
    assert not storage_endpoint._is_agent_storage_path_allowed(FileItem(path=str(download_root / ".." / "secret")))
    assert not storage_endpoint._is_agent_storage_path_allowed(FileItem(path=str(link)))


def test_agent_storage_remote_path_uses_configured_storage_root(monkeypatch):
    """
    远程存储按存储标识和配置根比较，不能跨存储或穿越根目录。
    """
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path="/library", storage="u115")]),
    )

    assert storage_endpoint._is_agent_storage_path_allowed(FileItem(storage="u115", path="/library"))
    assert storage_endpoint._is_agent_storage_path_allowed(FileItem(storage="u115", path="/library/movie"))
    assert not storage_endpoint._is_agent_storage_path_allowed(FileItem(storage="u115", path="/other"))
    assert not storage_endpoint._is_agent_storage_path_allowed(FileItem(storage="alipan", path="/library"))


def test_agent_storage_endpoint_fails_closed_before_provider_call(monkeypatch, tmp_path):
    """
    不在配置范围内时直接返回 403，不触发底层存储访问。
    """
    called = False

    class _StorageChain:
        """
        记录非法 Agent 请求是否越过权限边界。
        """

        def list_files(self, _fileitem):
            """
            仅记录副作用，非法路径不应到达本方法。
            """
            nonlocal called
            called = True
            return []

    monkeypatch.setattr(storage_endpoint.StorageChain, "list_files", _StorageChain().list_files)
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path=str(tmp_path / "allowed"))]),
    )

    with pytest.raises(HTTPException) as exc_info:
        storage_endpoint.list_agent_files(fileitem=FileItem(path="/"), _=object())

    assert exc_info.value.status_code == 403
    assert called is False


def test_manage_storage_guard_blocks_non_superuser_outside_configured_roots(monkeypatch, tmp_path):
    """
    非超级管理员不能借助文件管理器读写配置目录或构造穿越目标。
    """
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path=str(allowed))]),
    )
    manage_user = SimpleNamespace(is_superuser=False)
    superuser = SimpleNamespace(is_superuser=True)

    storage_endpoint._ensure_manage_storage_path(FileItem(path=str(allowed)), manage_user)
    storage_endpoint._ensure_manage_storage_path(FileItem(path="/config"), superuser)
    assert storage_endpoint._is_safe_storage_child_name("movie")
    assert not storage_endpoint._is_safe_storage_child_name("../config")
    assert not storage_endpoint._is_safe_storage_child_name("movie/secret")

    with pytest.raises(HTTPException) as exc_info:
        storage_endpoint._ensure_manage_storage_path(FileItem(path="/config"), manage_user)
    assert exc_info.value.status_code == 403

    escaped = storage_endpoint._storage_child_item(FileItem(path=str(allowed)), "../config")
    assert not storage_endpoint._is_agent_storage_path_allowed(escaped)


def test_remote_object_identity_must_match_path_before_delete(monkeypatch):
    """
    合法路径搭配云盘根目录或其他文件 ID 时必须拒绝，不能调用提供方。
    """
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path="/library", storage="u115")]),
    )
    monkeypatch.setattr(
        storage_endpoint.StorageChain,
        "get_item",
        lambda _chain, _fileitem: FileItem(
            storage="u115",
            path="/library/",
            fileid="42",
            type="dir",
        ),
    )
    deleted = False

    def _delete_file(_chain, _fileitem):
        """
        记录已伪造对象标识的删除请求是否被拒绝。
        """
        nonlocal deleted
        deleted = True
        return True

    monkeypatch.setattr(storage_endpoint.StorageChain, "delete_file", _delete_file)

    request_item = FileItem(storage="u115", path="/library", fileid="0", type="dir")
    with pytest.raises(HTTPException) as exc_info:
        storage_endpoint.delete(request_item, SimpleNamespace(is_superuser=False))

    assert exc_info.value.status_code == 403
    assert deleted is False


def test_verified_remote_object_is_used_for_provider_operation(monkeypatch):
    """
    通过核验后，底层必须收到服务端返回的对象，而不是客户端原始对象。
    """
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path="/library", storage="u115")]),
    )
    actual = FileItem(
        storage="u115",
        path="/library/",
        fileid="42",
        drive_id="drive-a",
        type="dir",
    )
    monkeypatch.setattr(
        storage_endpoint.StorageChain,
        "get_item",
        lambda _chain, _fileitem: actual,
    )
    received = []
    monkeypatch.setattr(
        storage_endpoint.StorageChain,
        "delete_file",
        lambda _chain, fileitem: received.append(fileitem) or True,
    )

    request_item = FileItem(
        storage="u115",
        path="/library",
        fileid="42",
        drive_id="drive-a",
        type="dir",
    )
    result = storage_endpoint.delete(request_item, SimpleNamespace(is_superuser=False))

    assert result.success is True
    assert received == [actual]


def test_rename_target_is_checked_in_source_parent(monkeypatch, tmp_path):
    """
    重命名目标必须是源对象同级路径，配置根目录不能被移出允许范围。
    """
    allowed = tmp_path / "library"
    allowed.mkdir()
    monkeypatch.setattr(
        storage_endpoint.DirectoryHelper,
        "get_dirs",
        staticmethod(lambda: [_directory(download_path=str(allowed))]),
    )
    source = FileItem(path=str(allowed), type="dir")
    target = storage_endpoint._storage_sibling_item(source, "moved")

    assert target.path == str(tmp_path / "moved")
    with pytest.raises(HTTPException) as exc_info:
        storage_endpoint._ensure_manage_storage_path(
            target,
            SimpleNamespace(is_superuser=False),
        )
    assert exc_info.value.status_code == 403


def test_remote_download_and_image_cleanup_temp_copy_while_preserving_local_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """
    验证远端存储在 ``TEMP_PATH`` 生成的下载/图片临时副本会在响应完成后删除，而本地存储源文件保持不变。
    """
    import asyncio

    temp_root = tmp_path / "temp"
    temp_root.mkdir()
    local_root = tmp_path / "local_media"
    local_root.mkdir()
    local_source = local_root / "poster.jpg"
    local_source.write_bytes(b"local-jpeg")

    remote_download_tmp = temp_root / "remote_movie.mkv"
    remote_download_tmp.write_bytes(b"remote-video")
    remote_image_tmp = temp_root / "remote_cover.jpg"
    remote_image_tmp.write_bytes(b"remote-jpeg")

    monkeypatch.setattr(
        storage_endpoint,
        "get_api_runtime_config_snapshot",
        lambda: SimpleNamespace(temp_path=temp_root),
    )
    monkeypatch.setattr(storage_endpoint, "_ensure_manage_storage_item", lambda item, _u: item)

    # 1. 远端 download 返回带后台清理任务的 FileResponse，执行后删除 TEMP_PATH 临时文件
    monkeypatch.setattr(storage_endpoint.StorageChain, "download_file", lambda _c, _i: remote_download_tmp)
    dl_resp = storage_endpoint.download(
        FileItem(storage="rclone", type="file", path="/movies/remote_movie.mkv", name="remote_movie.mkv"),
        SimpleNamespace(is_superuser=True),
    )
    assert dl_resp.background is not None
    asyncio.run(dl_resp.background())
    assert not remote_download_tmp.exists()

    # 2. 远端 image 读取字节后立即清理 TEMP_PATH 临时文件
    monkeypatch.setattr(storage_endpoint.StorageChain, "download_file", lambda _c, _i: remote_image_tmp)
    img_resp = storage_endpoint.image(
        FileItem(storage="u115", type="file", path="/movies/remote_cover.jpg", name="remote_cover.jpg"),
        SimpleNamespace(is_superuser=True),
    )
    assert img_resp.body == b"remote-jpeg"
    assert not remote_image_tmp.exists()

    # 3. 本地存储原文件绝不能被清理任务删除
    monkeypatch.setattr(storage_endpoint.StorageChain, "download_file", lambda _c, _i: local_source)
    local_dl = storage_endpoint.download(
        FileItem(storage="local", type="file", path=str(local_source), name="poster.jpg"),
        SimpleNamespace(is_superuser=True),
    )
    assert local_dl.background is None
    local_img = storage_endpoint.image(
        FileItem(storage="local", type="file", path=str(local_source), name="poster.jpg"),
        SimpleNamespace(is_superuser=True),
    )
    assert local_img.body == b"local-jpeg"
    assert local_source.exists()


@pytest.mark.parametrize("fail_at", [None, "2", "3", "1"])
def test_rename_publishes_only_successful_remote_items(monkeypatch, storage_accounts, fail_at):
    """
    递归改名只广播一次，包含中断前成功的项，不携带下载地址和提取码。
    """
    storage_accounts[0].type = "u115"
    principal = SimpleNamespace(is_superuser=True)
    folder = FileItem(storage="u115", path="/库/旧/", fileid="3", type="dir")
    files = [
        FileItem(storage="storage-a", path=f"/库/旧/{n}.mkv", name=f"{n}.mkv", extension="mkv",
                 type="file", fileid=n, pickcode="private", url="private")
        for n in ("1", "2")
    ]
    events = []
    monkeypatch.setattr(storage_endpoint.eventmanager, "send_event", lambda kind, data: events.append((kind, data)))
    monkeypatch.setattr(storage_endpoint, "StorageChain", lambda: SimpleNamespace(
        list_files=lambda *_args, **_kwargs: files,
        rename_file=lambda item, name: item.fileid != fail_at,
    ))
    monkeypatch.setattr(storage_endpoint, "get_api_runtime_config_snapshot", lambda: SimpleNamespace(
        media_extensions=[".mkv"], subtitle_extensions=[], audio_extensions=[]))
    monkeypatch.setattr(storage_endpoint, "ProgressHelper", lambda *_: SimpleNamespace(
        start=lambda: None, update=lambda **kw: None, end=lambda: None))
    monkeypatch.setattr(storage_endpoint, "MediaChain", lambda: SimpleNamespace(
        recognize_by_path=lambda path, **kw: SimpleNamespace(meta_info=path.stem, media_info=True)))
    monkeypatch.setattr(storage_endpoint, "TransferChain", lambda: SimpleNamespace(
        recommend_name=lambda meta, mediainfo: f"新的{meta}.mkv"))
    result = storage_endpoint.rename(folder, "新", True, principal)
    assert result.success == (fail_at is None)
    expected = [item for item in (*files, folder) if fail_at is None or int(item.fileid) < int(fail_at)]
    if not expected:
        assert not events
        return
    assert events == [(storage_endpoint.EventType.StorageChanged, {
        "operation": "rename", "provider": "u115", "storage": "storage-a",
        "items": [{"fileid": item.fileid, "path": item.path, "storage": "storage-a", "type": item.type,
                   "new_name": "新" if item is folder else f"新的{item.fileid}.mkv"} for item in expected],
    })]


def test_manual_rename_ignores_local_and_notification_failure(monkeypatch, storage_accounts):
    """
    本地改名不发布远端事件，事件总线异常不改变已成功的网盘操作结果。
    """
    events = []

    def fail(kind, data):
        """
        记录投递尝试后模拟总线异常。
        """
        events.append((kind, data))
        raise RuntimeError

    monkeypatch.setattr(storage_endpoint.eventmanager, "send_event", fail)
    monkeypatch.setattr(storage_endpoint, "StorageChain", lambda: SimpleNamespace(rename_file=lambda *_: True))
    for storage in ("local", "storage-b"):
        item = FileItem(storage=storage, type="file", path="/a.mkv", fileid="1")
        assert storage_endpoint.rename(item, "b.mkv", False, SimpleNamespace(is_superuser=True)).success
    assert len(events) == 1 and events[0][1]["storage"] == "storage-b"


@pytest.mark.parametrize("success", [True, False])
def test_delete_only_publishes_after_success(monkeypatch, storage_accounts, success):
    """
    删除前只读通知与成功回执共享关联标识，失败时不触发清理。
    """
    events = []

    def record(kind, data):
        """
        模拟插件登记临时标识。

        :param kind: 事件类型
        :param data: 变更数据
        """
        events.append(kind)
        if kind == storage_endpoint.ChainEventType.StorageDeleting:
            data["observations"]["test"] = "ticket"
        else:
            assert data["observations"]["test"] == "ticket"

    monkeypatch.setattr(storage_endpoint.eventmanager, "send_event", record)
    monkeypatch.setattr(storage_endpoint, "StorageChain", lambda: SimpleNamespace(delete_file=lambda item: success))
    item = FileItem(storage="storage-b", type="dir", fileid="8", path="/媒体/旧/")
    assert storage_endpoint.delete(item, SimpleNamespace(is_superuser=True)).success is success
    assert events == [storage_endpoint.ChainEventType.StorageDeleting] + (
        [storage_endpoint.EventType.StorageChanged] if success else [])
