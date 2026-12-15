/**
 * A photo, full screen. Tap a thumbnail of an animal and see the whole picture — the thumbnail
 * is a 48-pixel square and a Mait checking "is this her?" needs to see the cow, not a crop.
 */

import React from 'react';
import { Image, Modal, Pressable, StyleSheet, View } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

export default function PhotoViewer({
  uri,
  onClose,
}: {
  /** The picture to show; `null` keeps the viewer closed. */
  uri: string | null;
  onClose: () => void;
}): React.JSX.Element {
  const insets = useSafeAreaInsets();
  return (
    <Modal visible={!!uri} transparent animationType="fade" onRequestClose={onClose}>
      <View style={styles.root} testID="photo-viewer">
        {uri ? (
          <Pressable style={styles.fill} onPress={onClose} accessibilityRole="imagebutton">
            <Image
              source={{ uri }}
              style={styles.fill}
              resizeMode="contain"
              accessibilityIgnoresInvertColors
            />
          </Pressable>
        ) : null}
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Close"
          onPress={onClose}
          hitSlop={12}
          style={[styles.close, { top: insets.top + 12 }]}
          testID="photo-viewer-close"
        >
          <Ionicons name="close" size={26} color="#FFFFFF" />
        </Pressable>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: 'rgba(0,0,0,0.95)', justifyContent: 'center' },
  fill: { width: '100%', height: '100%' },
  close: {
    position: 'absolute',
    right: 16,
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: 'rgba(255,255,255,0.18)',
    alignItems: 'center',
    justifyContent: 'center',
  },
});
