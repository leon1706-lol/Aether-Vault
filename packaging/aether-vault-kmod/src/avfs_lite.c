// SPDX-License-Identifier: GPL-2.0-only
/*
 * avfs_lite: a read-only tree whose files are finished, verified copies on a local disk. The AV Driver runtime fills it
 * through ioctls (avfs_uapi.h) and seals it; reads and mappings then go straight to the copy, without user space. No
 * network, no parsing of remote data, no policy. While a copy is in the tree nobody can open it for writing.
 */
#include <linux/fs.h>
#include <linux/fs_context.h>
#include <linux/fs_parser.h>
#include <linux/file.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/namei.h>
#include <linux/pagemap.h>
#include <linux/rbtree.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/splice.h>
#include <linux/statfs.h>
#include <linux/uaccess.h>
#include <linux/uio.h>
#include <linux/version.h>
#include <linux/xarray.h>

#include "avfs_rules.h"
#include "avfs_uapi.h"

#define AVFS_MAGIC 0x41564653 /* "AVFS" */
#define AVFS_MAX_NODES (4u << 20)

struct avfs_node {
	struct rb_node by_name;  /* in the parent's `names` */
	struct rb_root names;    /* folder: children by name */
	struct xarray order;     /* folder: children by the position readdir gives them */
	struct file *backing;    /* file: the copy; NULL for a folder */
	struct avfs_node *parent;
	struct list_head all;
	u32 children;
	u64 ino;
	u64 size;
	s64 mtime;
	u16 len;
	char name[];
};

struct avfs_sb {
	kuid_t owner;
	kgid_t group;
	bool shared; /* readable by other users (containers); otherwise only by the owner, like a FUSE mount */
	struct rw_semaphore lock; /* adding against looking up */
	struct list_head nodes;
	struct avfs_node *root;
	u64 next_ino;
	u64 bytes;
	bool sealed;
};

static const struct inode_operations avfs_dir_iops;
static const struct file_operations avfs_dir_fops;
static const struct file_operations avfs_file_fops;

static struct avfs_node *avfs_node_new(struct avfs_sb *sbi, const char *name, unsigned int len)
{
	struct avfs_node *node;

	if (sbi->next_ino > AVFS_MAX_NODES)
		return ERR_PTR(-ENOSPC);
	node = kzalloc(sizeof(*node) + len + 1, GFP_KERNEL_ACCOUNT);
	if (!node)
		return ERR_PTR(-ENOMEM);
	node->names = RB_ROOT;
	xa_init_flags(&node->order, XA_FLAGS_ALLOC);
	node->ino = sbi->next_ino++;
	node->len = len;
	memcpy(node->name, name, len);
	list_add_tail(&node->all, &sbi->nodes);
	return node;
}

static int avfs_compare(const char *name, unsigned int len, const struct avfs_node *node)
{
	int order = memcmp(name, node->name, min_t(unsigned int, len, node->len));

	return order ? order : (int)len - (int)node->len;
}

static struct avfs_node *avfs_child(const struct avfs_node *folder, const char *name, unsigned int len)
{
	struct rb_node *at = folder->names.rb_node;

	while (at) {
		struct avfs_node *node = rb_entry(at, struct avfs_node, by_name);
		int order = avfs_compare(name, len, node);

		if (!order)
			return node;
		at = order < 0 ? at->rb_left : at->rb_right;
	}
	return NULL;
}

static int avfs_link(struct avfs_node *folder, struct avfs_node *child)
{
	struct rb_node **at = &folder->names.rb_node, *parent = NULL;
	u32 id;
	int error;

	error = xa_alloc(&folder->order, &id, child, xa_limit_31b, GFP_KERNEL_ACCOUNT);
	if (error)
		return error;
	while (*at) {
		struct avfs_node *node = rb_entry(*at, struct avfs_node, by_name);

		parent = *at;
		at = avfs_compare(child->name, child->len, node) < 0 ? &(*at)->rb_left : &(*at)->rb_right;
	}
	rb_link_node(&child->by_name, parent, at);
	rb_insert_color(&child->by_name, &folder->names);
	child->parent = folder;
	folder->children++;
	return 0;
}

static void avfs_stamp(struct inode *inode, s64 seconds)
{
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 6, 0)
	inode_set_ctime(inode, seconds, 0);
#else
	inode->i_ctime = (struct timespec64){ .tv_sec = seconds };
#endif
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 7, 0)
	inode_set_atime(inode, seconds, 0);
	inode_set_mtime(inode, seconds, 0);
#else
	inode->i_atime = inode->i_mtime = (struct timespec64){ .tv_sec = seconds };
#endif
}

static struct inode *avfs_inode(struct super_block *sb, struct avfs_node *node)
{
	struct avfs_sb *sbi = sb->s_fs_info;
	struct inode *inode = iget_locked(sb, node->ino);

	if (!inode)
		return ERR_PTR(-ENOMEM);
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 19, 0)
	if (!(inode_state_read_once(inode) & I_NEW))
		return inode;
#else
	if (!(inode->i_state & I_NEW))
		return inode;
#endif
	inode->i_private = node;
	inode->i_uid = sbi->owner;
	inode->i_gid = sbi->group;
	avfs_stamp(inode, node->mtime);
	if (node->backing) {
		inode->i_mode = S_IFREG | (sbi->shared ? 0444 : 0400);
		inode->i_size = node->size;
		inode->i_blocks = (node->size + 511) >> 9;
		inode->i_fop = &avfs_file_fops;
		set_nlink(inode, 1);
	} else {
		inode->i_mode = S_IFDIR | (sbi->shared ? 0555 : 0500);
		inode->i_op = &avfs_dir_iops;
		inode->i_fop = &avfs_dir_fops;
		set_nlink(inode, 2);
	}
	unlock_new_inode(inode);
	return inode;
}

static struct dentry *avfs_lookup(struct inode *dir, struct dentry *dentry, unsigned int flags)
{
	struct avfs_sb *sbi = dir->i_sb->s_fs_info;
	struct avfs_node *node;
	struct inode *inode = NULL;

	down_read(&sbi->lock);
	node = avfs_child(dir->i_private, dentry->d_name.name, dentry->d_name.len);
	up_read(&sbi->lock);
	if (node) {
		inode = avfs_inode(dir->i_sb, node);
		if (IS_ERR(inode))
			return ERR_CAST(inode);
	} else if (!READ_ONCE(sbi->sealed)) {
		return ERR_PTR(-ENOENT); /* nothing remembers a name that may still be added */
	}
	return d_splice_alias(inode, dentry);
}

static int avfs_iterate(struct file *file, struct dir_context *ctx)
{
	struct avfs_node *folder = file_inode(file)->i_private;
	struct avfs_sb *sbi = file_inode(file)->i_sb->s_fs_info;
	struct avfs_node *node;

	if (!dir_emit_dots(file, ctx))
		return 0;
	down_read(&sbi->lock);
	while (ctx->pos - 2 < folder->children) {
		node = xa_load(&folder->order, ctx->pos - 2);
		if (!node || !dir_emit(ctx, node->name, node->len, node->ino, node->backing ? DT_REG : DT_DIR))
			break;
		ctx->pos++;
	}
	up_read(&sbi->lock);
	return 0;
}

/* `path` has passed avfs_path_accepted. Makes the folders on the way and the file, all or nothing that matters: folders
 * left behind by a refusal are empty. */
static int avfs_insert(struct avfs_sb *sbi, const char *path, unsigned int len, struct file *backing, u64 size, s64 mtime)
{
	struct avfs_node *folder = sbi->root, *node;
	unsigned int start = 0, i;
	int error = 0;

	down_write(&sbi->lock);
	if (sbi->sealed) {
		error = -EROFS;
		goto out;
	}
	for (i = 0; i <= len; i++) {
		if (i < len && path[i] != '/')
			continue;
		node = avfs_child(folder, path + start, i - start);
		if (node && (i == len || node->backing)) {
			error = -EEXIST;
			goto out;
		}
		if (!node) {
			node = avfs_node_new(sbi, path + start, i - start);
			if (IS_ERR(node)) {
				error = PTR_ERR(node); /* GCOVR_EXCL_LINE: only when an allocation fails */
				goto out; /* GCOVR_EXCL_LINE: only when an allocation fails */
			}
			node->mtime = mtime;
			error = avfs_link(folder, node);
			if (error)
				goto out; /* freed with the mount ; GCOVR_EXCL_LINE: only when an allocation fails */
			if (i == len) {
				node->backing = backing;
				node->size = size;
				sbi->bytes += size;
			}
		}
		folder = node;
		start = i + 1;
	}
out:
	up_write(&sbi->lock);
	return error;
}

static int avfs_add(struct super_block *sb, const struct avfs_add __user *arg)
{
	struct avfs_sb *sbi = sb->s_fs_info;
	struct avfs_add add;
	struct inode *inode;
	struct file *backing;
	char *path;
	int error;

	if (copy_from_user(&add, arg, sizeof(add)))
		return -EFAULT;
	if (add.version != AVFS_ABI_VERSION || (add.flags & ~AVFS_ADD_VERITY))
		return -EINVAL;
	if (add.path_len == 0 || add.path_len > AVFS_PATH_MAX)
		return -ENAMETOOLONG;
	path = memdup_user_nul(u64_to_user_ptr(add.path), add.path_len);
	if (IS_ERR(path))
		return PTR_ERR(path);
	error = -EINVAL;
	if (!avfs_path_accepted(path, add.path_len))
		goto free_path;
	error = -EBADF;
	backing = fget(add.backing_fd);
	if (!backing)
		goto free_path;
	inode = file_inode(backing);
	error = -EINVAL;
	if (!S_ISREG(inode->i_mode) || !(backing->f_mode & FMODE_READ) || (backing->f_mode & FMODE_WRITE) ||
	    !backing->f_op->read_iter || i_size_read(inode) != add.size)
		goto put;
	error = -ELOOP;
	if (inode->i_sb->s_stack_depth) /* never on top of another layered file system, or of ourselves */
		goto put;
	error = -ENOKEY;
	if ((add.flags & AVFS_ADD_VERITY) && !IS_VERITY(inode))
		goto put;
	error = deny_write_access(backing); /* -ETXTBSY while somebody has it open for writing */
	if (error)
		goto put;
	error = avfs_insert(sbi, path, add.path_len, backing, add.size, add.mtime);
	if (!error)
		goto free_path;
	allow_write_access(backing);
put:
	fput(backing);
free_path:
	kfree(path);
	return error;
}

static long avfs_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct super_block *sb = file_inode(file)->i_sb;
	struct avfs_sb *sbi = sb->s_fs_info;

	if (cmd == AVFS_IOC_VERSION)
		return put_user((u32)AVFS_ABI_VERSION, (u32 __user *)arg);
	if (!uid_eq(current_fsuid(), sbi->owner))
		return -EPERM;
	switch (cmd) {
	case AVFS_IOC_ADD:
		return avfs_add(sb, (const struct avfs_add __user *)arg);
	case AVFS_IOC_SEAL:
		down_write(&sbi->lock);
		sbi->sealed = true;
		up_write(&sbi->lock);
		return 0;
	default:
		return -ENOTTY;
	}
}

static int avfs_open(struct inode *inode, struct file *file)
{
	struct avfs_node *node = inode->i_private;

	if (file->f_mode & FMODE_WRITE)
		return -EROFS;
	file->private_data = node->backing;
	return 0;
}

static ssize_t avfs_read_iter(struct kiocb *iocb, struct iov_iter *to)
{
	struct file *backing = iocb->ki_filp->private_data;

	if (iocb->ki_flags & IOCB_DIRECT)
		return -EINVAL;
	return vfs_iter_read(backing, to, &iocb->ki_pos, 0);
}

static ssize_t avfs_splice_read(struct file *in, loff_t *ppos, struct pipe_inode_info *pipe, size_t len,
				unsigned int flags)
{
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 5, 0)
	return copy_splice_read(in, ppos, pipe, len, flags);
#else
	return generic_file_splice_read(in, ppos, pipe, len, flags);
#endif
}

/* Mappings are the copy's own: the pages are shared with everyone who reads it. */
static int avfs_mmap(struct file *file, struct vm_area_struct *vma)
{
	struct file *backing = file->private_data;

	if ((vma->vm_flags & VM_SHARED) && (vma->vm_flags & VM_MAYWRITE))
		return -EPERM;
	if (!backing->f_op->mmap
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 16, 0)
	    && !backing->f_op->mmap_prepare
#endif
	)
		return -ENODEV;
	vma_set_file(vma, backing);
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 16, 0)
	return vfs_mmap(backing, vma);
#else
	return call_mmap(backing, vma);
#endif
}

static const struct inode_operations avfs_dir_iops = { .lookup = avfs_lookup };

static const struct file_operations avfs_dir_fops = {
	.llseek = generic_file_llseek,
	.read = generic_read_dir,
	.iterate_shared = avfs_iterate,
	.unlocked_ioctl = avfs_ioctl,
	.compat_ioctl = compat_ptr_ioctl,
};

static const struct file_operations avfs_file_fops = {
	.llseek = generic_file_llseek,
	.open = avfs_open,
	.read_iter = avfs_read_iter,
	.splice_read = avfs_splice_read,
	.mmap = avfs_mmap,
};

static int avfs_statfs(struct dentry *dentry, struct kstatfs *buf)
{
	struct avfs_sb *sbi = dentry->d_sb->s_fs_info;

	buf->f_type = AVFS_MAGIC;
	buf->f_bsize = PAGE_SIZE;
	buf->f_namelen = AVFS_NAME_MAX;
	down_read(&sbi->lock);
	buf->f_blocks = (sbi->bytes + PAGE_SIZE - 1) >> PAGE_SHIFT;
	buf->f_files = sbi->next_ino - 1;
	up_read(&sbi->lock);
	return 0;
}

static int avfs_show_options(struct seq_file *m, struct dentry *root)
{
	struct avfs_sb *sbi = root->d_sb->s_fs_info;

	seq_printf(m, ",uid=%u", from_kuid_munged(&init_user_ns, sbi->owner));
	if (sbi->shared)
		seq_puts(m, ",shared");
	return 0;
}

static const struct super_operations avfs_sops = {
	.statfs = avfs_statfs,
	.show_options = avfs_show_options,
};

static void avfs_free(struct avfs_sb *sbi)
{
	struct avfs_node *node, *next;

	if (!sbi)
		return;
	list_for_each_entry_safe(node, next, &sbi->nodes, all) {
		if (node->backing) {
			allow_write_access(node->backing);
			fput(node->backing);
		}
		xa_destroy(&node->order);
		kfree(node);
	}
	kfree(sbi);
}

struct avfs_options {
	kuid_t owner;
	bool shared;
};

enum { Opt_uid, Opt_shared };

static const struct fs_parameter_spec avfs_parameters[] = {
	fsparam_u32("uid", Opt_uid),
	fsparam_flag("shared", Opt_shared),
	{}
};

static int avfs_parse_param(struct fs_context *fc, struct fs_parameter *param)
{
	struct avfs_options *options = fc->fs_private;
	struct fs_parse_result result;
	int opt = fs_parse(fc, avfs_parameters, param, &result);

	if (opt < 0)
		return opt;
	if (opt == Opt_shared) {
		options->shared = true;
		return 0;
	}
	options->owner = make_kuid(current_user_ns(), result.uint_32);
	return uid_valid(options->owner) ? 0 : -EINVAL;
}

static int avfs_fill_super(struct super_block *sb, struct fs_context *fc)
{
	struct avfs_options *options = fc->fs_private;
	struct avfs_sb *sbi;
	struct inode *inode;

	sbi = kzalloc(sizeof(*sbi), GFP_KERNEL);
	if (!sbi)
		return -ENOMEM;
	init_rwsem(&sbi->lock);
	INIT_LIST_HEAD(&sbi->nodes);
	sbi->owner = options->owner;
	sbi->shared = options->shared;
	sbi->group = current_fsgid();
	sbi->next_ino = 1;
	sb->s_fs_info = sbi; /* freed by avfs_kill_sb */
	sb->s_magic = AVFS_MAGIC;
	sb->s_op = &avfs_sops;
	sb->s_flags |= SB_RDONLY | SB_NOSUID | SB_NODEV;
	sb->s_blocksize = PAGE_SIZE;
	sb->s_blocksize_bits = PAGE_SHIFT;
	sb->s_maxbytes = MAX_LFS_FILESIZE;
	sb->s_time_gran = 1;
	sb->s_stack_depth = 1;
	sbi->root = avfs_node_new(sbi, "", 0);
	if (IS_ERR(sbi->root))
		return PTR_ERR(sbi->root); /* GCOVR_EXCL_LINE: only when an allocation fails */
	inode = avfs_inode(sb, sbi->root);
	if (IS_ERR(inode))
		return PTR_ERR(inode); /* GCOVR_EXCL_LINE: only when an allocation fails */
	sb->s_root = d_make_root(inode);
	return sb->s_root ? 0 : -ENOMEM;
}

static int avfs_get_tree(struct fs_context *fc)
{
	return get_tree_nodev(fc, avfs_fill_super);
}

static void avfs_free_fc(struct fs_context *fc)
{
	kfree(fc->fs_private);
}

static const struct fs_context_operations avfs_context_ops = {
	.parse_param = avfs_parse_param,
	.get_tree = avfs_get_tree,
	.free = avfs_free_fc,
};

static int avfs_init_fs_context(struct fs_context *fc)
{
	struct avfs_options *options = kzalloc(sizeof(*options), GFP_KERNEL);

	if (!options)
		return -ENOMEM;
	options->owner = current_fsuid();
	fc->fs_private = options;
	fc->ops = &avfs_context_ops;
	return 0;
}

static void avfs_kill_sb(struct super_block *sb)
{
	struct avfs_sb *sbi = sb->s_fs_info;

	kill_anon_super(sb);
	avfs_free(sbi);
}

static struct file_system_type avfs_type = {
	.owner = THIS_MODULE,
	.name = "avfs_lite",
	.init_fs_context = avfs_init_fs_context,
	.parameters = avfs_parameters,
	.kill_sb = avfs_kill_sb,
};
MODULE_ALIAS_FS("avfs_lite");

static int __init avfs_module_init(void)
{
	return register_filesystem(&avfs_type);
}

static void __exit avfs_module_exit(void)
{
	unregister_filesystem(&avfs_type);
}

module_init(avfs_module_init);
module_exit(avfs_module_exit);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Aether-Vault: finished, verified files read straight from their local copy");
MODULE_AUTHOR("Leon Schwarzkopf");
MODULE_VERSION("1.0.0");
